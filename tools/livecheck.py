"""Live data check: run livecheck.bat (or `python tools/livecheck.py [--json]`) before switching to live data.

Runs each connector's own `test()` with the keys in config.yaml and prints one plain line per feed plus a verdict.
It never starts the app, trades, or changes config.yaml or the app database, and never prints any part of a key.
Exit code: 0 = every essential feed is OK, 1 = at least one is not, 2 = the check itself could not run.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Optional
from urllib.parse import quote, quote_plus

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT_S = 20.0
SLOW_TIMEOUT_S = {"aisstream": 30.0}   # its test() allows 20 s to connect, then listens for 5 s
KEYS_HELP = "Steps are in docs/API_KEYS.md."


@dataclass(frozen=True)
class Feed:
    label: str
    essential: bool = False
    signup: str = ""                    # what to do when the key is missing


FEEDS: dict[str, Feed] = {
    "aisstream": Feed("Ship positions (AISStream)", True, "Get a free key at aisstream.io."),
    "prices": Feed("Oil prices (Yahoo)", True),
    "eia": Feed("US oil stocks and spot prices (EIA)", signup="Get a free key at eia.gov/opendata."),
    "alphavantage": Feed("Backup prices (Alpha Vantage)", signup="Get a free key at alphavantage.co."),
    "flights": Feed("Aircraft (adsb.lol / OpenSky)"),
    "opensky": Feed("OpenSky login (more aircraft data)",
                    signup="Get a free client id and secret at opensky-network.org; both are needed."),
    "weather": Feed("Weather (Open-Meteo)"),
    "aishub": Feed("Second ship source (AISHub)", signup="Needs a username from aishub.net."),
    "datalastic": Feed("Ship details (Datalastic, paid)", signup="Needs a paid key from datalastic.com."),
}


@dataclass
class Result:
    name: str
    label: str
    essential: bool
    status: str                         # OK | FAILED | NO KEY | SKIPPED
    detail: str
    next_step: str


# ---- keeping keys out of the output ----
def secrets_of(settings: Any) -> list[str]:
    values = list((settings.data.get("keys") or {}).values())
    values += [v for k, v in os.environ.items() if k.upper().startswith("TW_KEYS__")]
    return [str(v).strip() for v in values if v and str(v).strip()]


def scrub(text: Any, secrets: Iterable[str]) -> str:
    """Hide every run of 4+ characters shared with a key (so also cut-off or URL-encoded copies); shorten; ASCII."""
    s = re.sub(r"(?i)\b(?:https?|wss?)://(?:[^/\s@'\"]*@)?([^/\s?'\"]+)[^\s'\"]*", r"\1", str(text))
    low, hide = s.lower(), set()
    for secret in secrets:
        for form in {secret.lower(), quote(secret, safe="").lower(), quote_plus(secret).lower()}:
            n = min(4, len(form))
            for piece in {form[i:i + n] for i in range(len(form) - n + 1)}:
                at = low.find(piece)
                while at >= 0:
                    hide.update(range(at, at + n))
                    at = low.find(piece, at + 1)
    s = "".join("\0" if i in hide else c for i, c in enumerate(s[:len(low)]))
    s = " ".join(re.sub("\0+", "[hidden]", s).split())
    s = s.encode("ascii", "replace").decode()
    return s if len(s) <= 160 else s[:157] + "..."


# ---- plain-language advice ----
def advice(raw: str, uses_key: bool) -> str:
    """What to do about a failure, from the raw error text."""
    t = re.sub(r"(?:https?|wss?)://\S+", "", raw.lower())

    def has(*words: str) -> bool:
        return any(w in t for w in words)

    if has("proxy"):
        return "This network is blocking the site. Try another connection, or ask whoever runs the network."
    if has("429", "rate limit", "too many requests", "premium", "requests per"):
        return "The service says too many requests. Wait a while (up to a day for free keys), then run this again."
    if uses_key and has("401", "403", "400 bad", "api key", "api_key", "apikey", "rejected", "invalid", "not valid",
                        "unauthorized", "forbidden", "no messages"):
        return "Check the key was copied in full into config.yaml, close TankerWatch if it is open, then run this again."
    if has("timed out", "timeout"):
        return "Check your internet connection and run this again in a few minutes."
    if has("connect", "getaddrinfo", "name resolution", "ssl", "certificate", "unreachable"):
        return "Check your internet connection, firewall and VPN, then run this again."
    if has("no data"):
        return ("Check your internet connection and the key, " if uses_key else "Check your internet connection, ") + \
            "then run this again in a few minutes."
    return "Run this again in a few minutes. If it keeps failing, send this line to whoever looks after TankerWatch."


# ---- checks ----
async def attempt(work: Awaitable[tuple[bool, str]], timeout: float) -> tuple[bool, str]:
    """Await `work`, but give up at `timeout` even if it ignores cancellation."""
    task = asyncio.ensure_future(work)
    done, _ = await asyncio.wait({task}, timeout=timeout)
    if not done:
        task.cancel()
        return False, f"timed out after {timeout:g} seconds"
    try:
        ok, detail = task.result()
        return bool(ok), str(detail)
    except (Exception, asyncio.CancelledError) as e:  # noqa: BLE001 - any failure is a report line
        return False, f"{type(e).__name__}: {e}"


def need_positions(ok: bool, detail: str) -> tuple[bool, str]:
    """AISStream's test() counts every message; only real position reports prove the feed is usable."""
    if not ok:
        return ok, detail
    m = re.search(r"(\d+) positions", detail)
    if m and int(m[1]) > 0:
        return True, detail
    return False, "connected, but no ship position messages arrived"


# prices.test() and flights.test() do not try the optional keys, so these use the connectors' own fetch methods.
async def check_eia(prices: Any) -> tuple[bool, str]:
    import httpx
    async with httpx.AsyncClient() as client:
        rows = await prices.fetch_eia(client, force=True)
    return bool(rows), f"{len(rows)} data points" if rows else "no data returned"


async def check_alphavantage(prices: Any) -> tuple[bool, str]:
    import httpx
    from tankerwatch.ingest.prices import ALPHAVANTAGE_FUNCTIONS
    # Mark all but the first series as fresh: one request proves the key and stays inside the free limit.
    prices._last_av_at = dict.fromkeys(list(ALPHAVANTAGE_FUNCTIONS)[1:], time.time())
    async with httpx.AsyncClient() as client:
        rows = await prices.fetch_alphavantage(client)
    return bool(rows), f"{len(rows)} data points" if rows else "no data returned"


async def check_opensky(flights: Any) -> tuple[bool, str]:
    import httpx
    async with httpx.AsyncClient() as client:
        token = await flights._opensky_token(client)
    return bool(token), "login accepted" if token else "login gave no access"


#: name -> (connector that owns it, key names, check)
EXTRAS: dict[str, tuple[str, tuple[str, ...], Callable[[Any], Awaitable[tuple[bool, str]]]]] = {
    "eia": ("prices", ("eia",), check_eia),
    "alphavantage": ("prices", ("alphavantage",), check_alphavantage),
    "opensky": ("flights", ("opensky_client_id", "opensky_client_secret"), check_opensky),
}


async def check_feed(name: str, feed: Feed, connectors: dict[str, Any], skipped: dict[str, str], settings: Any,
                     secrets: list[str], timeout: Optional[float]) -> Result:
    def result(status: str, detail: str, next_step: str = "Nothing to do.") -> Result:
        return Result(name, feed.label, feed.essential, status, scrub(detail, secrets), next_step)

    owner, keys, extra = EXTRAS.get(name, (name, (), None))
    conn = connectors.get(owner)
    if conn is None:
        return result("FAILED", f"could not be loaded: {skipped.get(owner, 'missing')}",
                      "Run livecheck.bat so it can install what is missing. If that does not help, reinstall TankerWatch.")
    keys = keys or (tuple(conn.key_names) if conn.requires_key else ())
    has_key = settings.has_key(*keys) if extra else conn.key_present()
    paid = conn.monthly_cost_usd > 0
    if not conn.enabled():
        turn_on = f"set connectors.{owner}.enabled to true in config.yaml"
        if feed.essential:
            return result("FAILED", "turned off in config.yaml", f"To use live data, {turn_on}.")
        return result("SKIPPED", "optional, turned off", f"Nothing to do. To use it, {turn_on}.")
    if not has_key:
        if paid:
            return result("SKIPPED", "optional paid feed, no key", "Nothing to do unless you want to pay for it.")
        todo = f"{feed.signup} Put it in config.yaml under keys: {', '.join(keys)}. {KEYS_HELP}".strip()
        return result("NO KEY", "no key in config.yaml", todo if feed.essential else f"Optional. {todo}")

    limit = SLOW_TIMEOUT_S.get(name, TIMEOUT_S) if timeout is None else timeout
    ok, detail = await attempt(extra(conn) if extra else conn.test(), limit)
    if name == "aisstream":
        ok, detail = need_positions(ok, detail)
    return result("OK", detail) if ok else result("FAILED", detail, advice(detail, bool(keys)))


async def run_checks(connectors: dict[str, Any], settings: Any, skipped: Optional[dict[str, str]] = None,
                     timeout: Optional[float] = None) -> list[Result]:
    """Check every feed at the same time; results come back in FEEDS order."""
    secrets = secrets_of(settings)
    return list(await asyncio.gather(*(check_feed(n, f, connectors, skipped or {}, settings, secrets, timeout)
                                       for n, f in FEEDS.items())))


# ---- output ----
def verdict(results: list[Result]) -> tuple[bool, str]:
    bad = [r.label for r in results if r.essential and r.status != "OK"]
    if bad:
        return False, f"NOT READY: fix {' and '.join(bad)} first. Stay on simulation until then."
    return True, "READY: ship positions and prices both work. You can switch to live data."


def line(r: Result) -> str:
    kind = "essential" if r.essential else "optional"
    return f"{r.status:<8} {r.label} [{kind}]: {r.detail}" + ("" if r.status == "OK" else f". NEXT: {r.next_step}")


def report(results: list[Result], as_json: bool) -> int:
    ready, text = verdict(results)
    if as_json:
        print(json.dumps({"ready": ready, "verdict": text, "feeds": [asdict(r) for r in results]}, indent=2))
    else:
        print("\n".join(line(r) for r in results) + f"\n\n{text}")
    return 0 if ready else 1


def load() -> tuple[dict[str, Any], Any, dict[str, str]]:
    """Import the app (after main() has pointed its data folder elsewhere) and build, but never start, its connectors."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tankerwatch.config import settings
    from tankerwatch.scheduler import Scheduler
    if not isinstance(settings.data.get("keys"), dict):
        raise ValueError("keys section")
    sched = Scheduler()
    sched.build_connectors()
    return sched.connectors, settings, sched.skipped


async def close_db() -> None:
    """Close the throw-away database if a connector opened one, so Windows lets us delete it."""
    db = sys.modules.get("tankerwatch.db")
    if db is not None and db._db is not None:
        await db._db.close()
        db._db = None


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Check every TankerWatch data feed before using live data.")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    as_json = ap.parse_args(argv).json
    if not as_json:
        print("Checking the data feeds. This takes up to 30 seconds...\n", flush=True)

    # Some connectors keep call counters in the database: give them a throw-away one instead of the app's.
    tmp, old_dir = tempfile.mkdtemp(prefix="tw-livecheck-"), os.environ.get("TW_APP__DATA_DIR")
    os.environ["TW_APP__DATA_DIR"] = tmp
    old_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)   # library logs can contain request URLs with keys
    loop = asyncio.new_event_loop()     # not asyncio.run(): it would wait for a stuck worker thread
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            async def work() -> list[Result]:
                connectors, settings, skipped = load()
                try:
                    return await run_checks(connectors, settings, skipped)
                finally:
                    await close_db()
            results = loop.run_until_complete(work())
    except Exception as e:  # noqa: BLE001 - never show the message: YAML errors quote the file, keys included
        what = type(e).__name__
        if isinstance(e, ModuleNotFoundError):
            text = "Part of TankerWatch is not installed. Run livecheck.bat, which installs it."
        elif type(e).__module__.startswith("yaml") or isinstance(e, (ValueError, AttributeError, TypeError)):
            text = "config.yaml could not be read. Compare its layout with config.example.yaml and fix it."
        else:
            text = "Run it again. If it keeps failing, send this line to whoever looks after TankerWatch."
        text = f"NOT READY: the check could not run ({what}). {text}"
        print(json.dumps({"ready": False, "verdict": text, "feeds": []}, indent=2) if as_json else text)
        return 2
    finally:
        logging.disable(old_level)
        if old_dir is None:
            os.environ.pop("TW_APP__DATA_DIR", None)
        else:
            os.environ["TW_APP__DATA_DIR"] = old_dir
        shutil.rmtree(tmp, ignore_errors=True)
    return report(results, as_json)


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    logging.disable(logging.CRITICAL)
    os._exit(code)                      # a feed that hung may have left a thread that would block a normal exit
