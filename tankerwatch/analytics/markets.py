"""Markets screen backend: watchlist, chart bars per range, quotes, signal bands, simulated equities.

Every bar lives in the shared `prices` table. Because daily and 5-minute bars share that table, writers should
tag the bar size at the end of `source`: "yahoo:1d", "yahoo:5m", "simulator:tick". Untagged rows still work: one
stamped exactly midnight UTC with open/high/low is a daily bar, and so is a row that is alone in its UTC day.
"""
from __future__ import annotations

import logging
import math
import random
import re
import zlib
from datetime import datetime, time, timedelta, timezone
from typing import Any, Iterable, Optional

from ..bus import bus
from ..config import settings
from ..db import Database, _dt, _iso, replay_filter_for
from ..models import PricePoint, clock_offset, end_of_day, read_cap, utcnow

log = logging.getLogger("tankerwatch.analytics.markets")

OIL = "CL=F"
FUTURES = {"CL=F", "BZ=F"}
#: Symbols the fleet simulator prices itself when nothing else is known (``ingest.simulator.PriceModel.SYMBOLS``).
_SIMULATOR_SYMBOLS_FALLBACK = frozenset({"CL=F", "BZ=F", "USO", "BNO"})
_shadow_series_removed = False


def simulator_symbols() -> frozenset[str]:
    """Symbols the fleet simulator writes its own daily bars and ticks for, when it is enabled in simulation mode.

    The Markets module must never write a second, made-up series for them (Donald's PR #20 finding 4 / HANDOFF-C):
    the simulator is the only writer of the traded instrument's prices, so a replay never fills at a shadow bar.
    Empty outside simulation mode or when the simulator connector is switched off.
    """
    if settings.data_mode != "simulation" or not settings.get("connectors.simulator.enabled", True):
        return frozenset()
    try:
        from ..ingest.simulator import PriceModel
        return frozenset(PriceModel.SYMBOLS)
    except Exception:  # noqa: BLE001 - the simulator module is optional
        return _SIMULATOR_SYMBOLS_FALLBACK
MAX_SYMBOLS = 40
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.=\-]{0,11}$|^\^[A-Z0-9]{1,11}$")
_TAG_RE = re.compile(r":(?:(\d+)(m|h|d)|tick)$")

# symbol -> (name, group, reference price for simulation, beta to WTI, daily noise)
INSTRUMENTS: dict[str, tuple[str, str, float, float, float]] = {
    "CL=F": ("WTI Crude (NYMEX)", "Oil futures", 71.4, 1.0, 0.0),
    "BZ=F": ("Brent Crude (ICE)", "Oil futures", 75.2, 0.96, 0.003),
    "USO": ("United States Oil Fund", "Oil ETFs", 74.1, 0.97, 0.002),
    "BNO": ("United States Brent Oil Fund", "Oil ETFs", 30.5, 0.94, 0.003),
    "XOM": ("Exxon Mobil", "Oil majors", 112.4, 0.45, 0.009),
    "CVX": ("Chevron", "Oil majors", 156.9, 0.45, 0.009),
    "SHEL": ("Shell", "Oil majors", 68.3, 0.48, 0.009),
    "BP": ("BP", "Oil majors", 34.0, 0.52, 0.011),
    "TTE": ("TotalEnergies", "Oil majors", 62.0, 0.46, 0.009),
    "COP": ("ConocoPhillips", "Producers", 104.0, 0.65, 0.011),
    "OXY": ("Occidental Petroleum", "Producers", 50.0, 0.75, 0.013),
    "VLO": ("Valero Energy", "Refiners", 132.0, 0.25, 0.017),
    "MPC": ("Marathon Petroleum", "Refiners", 150.0, 0.25, 0.016),
    "PSX": ("Phillips 66", "Refiners", 126.0, 0.25, 0.015),
    "FRO": ("Frontline", "Tanker owners", 19.8, 0.15, 0.024),
    "STNG": ("Scorpio Tankers", "Tanker owners", 52.1, 0.12, 0.023),
    "DHT": ("DHT Holdings", "Tanker owners", 11.4, 0.14, 0.021),
    "CMBT": ("CMB.TECH (was Euronav)", "Tanker owners", 16.5, 0.12, 0.020),
    "INSW": ("International Seaways", "Tanker owners", 43.0, 0.14, 0.022),
    "TNK": ("Teekay Tankers", "Tanker owners", 45.0, 0.14, 0.023),
}
DEFAULT_WATCHLIST = list(INSTRUMENTS)

# range -> (window, bar size in seconds)
RANGES: dict[str, tuple[timedelta, int]] = {
    "1d": (timedelta(days=1), 300),
    "1w": (timedelta(days=7), 300),
    "1m": (timedelta(days=31), 86400),
    "3m": (timedelta(days=92), 86400),
    "1y": (timedelta(days=366), 86400),
}


# ---- watchlist ----
def normalize_symbols(symbols: Iterable[Any]) -> list[str]:
    """Upper-case, validate and de-duplicate. Raises ValueError with a message fit for the UI."""
    out: list[str] = []
    for raw in symbols:
        s = str(raw).strip().upper()
        if not s:
            continue
        if not _SYMBOL_RE.match(s):
            raise ValueError(f"not a valid ticker: {s[:20]!r}")
        if s not in out:
            out.append(s)
    if not out:
        raise ValueError("the watchlist needs at least one ticker")
    if len(out) > MAX_SYMBOLS:
        raise ValueError(f"the watchlist holds at most {MAX_SYMBOLS} tickers")
    return out


def watchlist() -> list[str]:
    """The same config key drives the prices connector, so editing the list changes what is fetched."""
    try:
        return normalize_symbols(settings.get("connectors.prices.symbols") or DEFAULT_WATCHLIST)
    except (TypeError, ValueError):
        return list(DEFAULT_WATCHLIST)


def set_watchlist(symbols: Iterable[Any]) -> list[str]:
    clean = normalize_symbols(symbols)
    settings.save({"connectors": {"prices": {"symbols": clean}}})
    return clean


# ---- reading bars ----
def _replay_active() -> bool:
    """True while a blind replay owns the clock (``tankerwatch.replay``); never raises (the module is optional)."""
    try:
        from .. import replay
        return replay.active() is not None
    except Exception:  # noqa: BLE001
        return False


def _upto() -> datetime:
    """Upper bound of every read: five minutes of feed slack, except while a replay runs or the app clock is behind
    real time (docs/REPLAY.md): then exactly the read cap (the replay clock, pinned at a hold), so no bar after
    the replay clock is ever shown. Keyed on the replay itself, not on the sign of the offset: a rehearsal on
    simulated data runs with a clock *ahead* of wall time and leaked the next intraday bar (BR-5)."""
    if _replay_active() or clock_offset() < timedelta(0):
        return read_cap()
    return utcnow() + timedelta(minutes=5)


def bar_seconds(source: str | None) -> int | None:
    """Bar size from the tag; 0 for a single tick, None when untagged."""
    m = _TAG_RE.search(source or "")
    if m and not m[1]:
        return 0
    return int(m[1]) * {"m": 60, "h": 3600, "d": 86400}[m[2]] if m else None


def _is_sim(source: str | None) -> bool:
    return (source or "").startswith("sim")


def _pick_sources(rows: list[dict], mode: str) -> list[dict]:
    """Never blend made-up and real prices in one series."""
    real = [r for r in rows if not _is_sim(r["source"])]
    if mode == "live":
        return real
    sim = [r for r in rows if _is_sim(r["source"])]
    if mode == "simulation":
        return sim or real
    return real or sim


def _is_midnight_bar(row: dict) -> bool:
    return row["ts"][11:19] == "00:00:00" and "." not in row["ts"] and None not in (row["open"], row["high"], row["low"])


def _is_daily(row: dict, untagged_per_day: dict[str, int]) -> bool:
    secs = bar_seconds(row["source"])
    if secs is not None:
        return secs >= 86400
    if _is_midnight_bar(row):
        return True
    return untagged_per_day.get(row["ts"][:10], 0) <= 1


def _bar(rows: list[dict], t: datetime) -> dict[str, Any]:
    first, last = rows[0], rows[-1]
    vols = [r["volume"] for r in rows if r["volume"] is not None]
    prices = [v for r in rows for v in (r["open"], r["high"], r["low"], r["close"]) if v is not None]
    return {"t": int(t.timestamp() * 1000), "o": first["open"] if first["open"] is not None else first["close"],
            "h": max(prices), "l": min(prices), "c": last["close"], "v": sum(vols) if vols else None}


def build_bars(rows: list[dict], seconds: int) -> list[dict[str, Any]]:
    """Raw price rows (ts ascending) -> OHLC bars of `seconds`. Daily rows never leak into intraday bars."""
    counts: dict[str, int] = {}
    for r in rows:
        if bar_seconds(r["source"]) is None:
            counts[r["ts"][:10]] = counts.get(r["ts"][:10], 0) + 1
    daily = [r for r in rows if _is_daily(r, counts)]
    intra = [r for r in rows if not _is_daily(r, counts)]

    if seconds < 86400:
        groups: dict[int, list[dict]] = {}
        for r in intra:
            key = int(_dt(r["ts"]).timestamp()) // seconds * seconds
            groups.setdefault(key, []).append(r)
        return [_bar(g, datetime.fromtimestamp(k, timezone.utc)) for k, g in sorted(groups.items())]

    by_day: dict[str, dict[str, list[dict]]] = {}
    for kind, src in (("d", daily), ("i", intra)):
        for r in src:
            by_day.setdefault(r["ts"][:10], {}).setdefault(kind, []).append(r)
    out = []
    days = sorted(by_day)
    for day in days:
        g = by_day[day]
        t = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
        if "d" not in g:
            out.append(_bar(g["i"], t))
            continue
        bar = _bar(g["d"][-1:], t)
        if day == days[-1] and "i" in g:  # the newest daily bar is still forming: let intraday move it
            live = _bar(g["i"], t)
            bar.update(h=max(bar["h"], live["h"]), l=min(bar["l"], live["l"]), c=live["c"])
        out.append(bar)
    return out


async def _rows(db: Database, symbol: str, since: datetime, until: datetime) -> list[dict]:
    cur = await db.conn.execute(
        "SELECT ts,open,high,low,close,volume,source FROM prices WHERE symbol=? AND ts>=? AND ts<=? ORDER BY ts",
        (symbol, _iso(since), _iso(until)))
    return [dict(r) for r in await cur.fetchall()]


async def price_range(db: Database, symbol: str, range_: str) -> dict[str, Any]:
    """Bars for one symbol. The window ends at the newest bar, so weekends still show the last session."""
    if range_ not in RANGES:
        raise ValueError(f"range must be one of {', '.join(RANGES)}")
    symbol = normalize_symbols([symbol])[0]
    window, seconds = RANGES[range_]
    mode = settings.data_mode
    now = utcnow()
    # One extra week covers a market that has been shut over a long weekend.
    rows = _pick_sources(await _rows(db, symbol, now - window - timedelta(days=7), _upto()), mode)
    bars = build_bars(rows, seconds)
    if bars:
        cutoff = bars[-1]["t"] - window.total_seconds() * 1000
        bars = [b for b in bars if b["t"] > cutoff]
    bands = await signal_bands(db, bars[0]["t"], bars[-1]["t"]) if bars else []
    name, group, *_ = INSTRUMENTS.get(symbol, (symbol, "Other"))
    return {"symbol": symbol, "name": name, "group": group, "range": range_, "interval": "1d" if seconds == 86400 else "5m",
            "bars": bars, "signal_bands": bands, "source": rows[-1]["source"] if rows else None}


async def signal_bands(db: Database, start_ms: int, end_ms: int) -> list[dict[str, Any]]:
    """Stretches where the TankerWatch signal was long or short: [{start, end, direction}] in epoch ms."""
    name = await latest_signal_name(db)
    if not name:
        return []
    start = datetime.fromtimestamp(start_ms / 1000, timezone.utc)
    end = datetime.fromtimestamp(end_ms / 1000, timezone.utc)
    part, pp = replay_filter_for(db, "replay_id", "signals")   # never another replay's signal rows
    cur = await db.conn.execute(  # the last signal before the window is the one in force when it opens
        f"""SELECT ts, direction FROM signals WHERE name=? AND ts<=? AND {part} AND ts>=COALESCE(
             (SELECT MAX(ts) FROM signals WHERE name=? AND ts<=? AND {part}), '') ORDER BY ts""",
        (name, _iso(end), *pp, name, _iso(start), *pp))
    bands: list[dict[str, Any]] = []
    current: Optional[dict[str, Any]] = None
    for r in await cur.fetchall():
        t = max(start_ms, int(_dt(r["ts"]).timestamp() * 1000))
        if current and current["direction"] == r["direction"]:
            continue
        if current:
            current["end"] = t
            bands.append(current)
        current = {"start": t, "end": end_ms, "direction": r["direction"]}
    if current:
        bands.append(current)
    return [b for b in bands if b["direction"] != "flat" and b["end"] > b["start"]]


async def latest_signal_name(db: Database) -> str | None:
    """Name of the newest signal as of the (replay) clock: a name, not a value, but capped like every other read."""
    part, pp = replay_filter_for(db, "replay_id", "signals")
    cur = await db.conn.execute(f"SELECT name FROM signals WHERE ts<=? AND {part} ORDER BY ts DESC, id DESC LIMIT 1",
                                (_iso(read_cap()), *pp))
    r = await cur.fetchone()
    return r["name"] if r else None


async def daily_closes(db: Database, symbol: str, days: int) -> list[tuple[str, float]]:
    """[(YYYY-MM-DD, close)] oldest first. Aggregated in SQL so it stays quick with months of 5-minute bars."""
    # SQLite fills bare columns (close) from the row that supplied MAX(ts).
    cur = await db.conn.execute(
        """SELECT substr(ts,1,10) AS day, source, MAX(ts) AS ts, close, COUNT(*) AS n FROM prices
           WHERE symbol=? AND ts>=? AND ts<=? GROUP BY day, source ORDER BY day, MAX(ts)""",
        (symbol, _iso(utcnow() - timedelta(days=days)), _iso(_upto())))
    rows = _pick_sources([dict(r) for r in await cur.fetchall()], settings.data_mode)
    by_day: dict[str, list[dict]] = {}
    for r in rows:
        by_day.setdefault(r["day"], []).append(r)
    last_day = max(by_day, default=None)
    out = []
    for day, group in sorted(by_day.items()):
        official = [r for r in group if (bar_seconds(r["source"]) or 0) >= 86400]
        intraday = [r for r in group if r not in official]
        use = intraday if (day == last_day and intraday) else (official or intraday)
        out.append((day, use[-1]["close"]))
    return out


async def quotes(db: Database, symbols: list[str] | None = None) -> list[dict[str, Any]]:
    out = []
    for s in symbols or watchlist():
        closes = await daily_closes(db, s, 45)
        cur = await db.conn.execute("SELECT MAX(ts) AS ts FROM prices WHERE symbol=? AND ts<=?", (s, _iso(_upto())))
        ts = (await cur.fetchone())["ts"]
        last = closes[-1][1] if closes else None
        prev = closes[-2][1] if len(closes) > 1 else None
        name, group, *_ = INSTRUMENTS.get(s, (s, "Other"))
        out.append({"symbol": s, "name": name, "group": group, "last": last, "prev_close": prev,
                    "change_pct": (last / prev - 1) * 100 if last is not None and prev else None,
                    "ts": ts if closes else None, "spark": [c for _, c in closes[-30:]]})
    return out


# ---- simulation (offline mode only) ----
def _rng(*parts: Any) -> random.Random:
    return random.Random(zlib.crc32(":".join(map(str, parts)).encode()))


def _params(symbol: str) -> tuple[float, float, float]:
    if symbol in INSTRUMENTS:
        return INSTRUMENTS[symbol][2:]
    r = _rng("params", symbol)
    return round(r.uniform(15, 150), 2), r.uniform(0.1, 0.6), 0.015


def _session(symbol: str, day: datetime) -> tuple[datetime, int]:
    """(first 5-minute bar, number of bars). US cash session 14:30-21:00 UTC; futures nearly round the clock."""
    if symbol in FUTURES:
        return day, 276
    return datetime.combine(day.date(), time(14, 30), timezone.utc), 78


def synth_bars(symbol: str, oil_returns: dict[str, float], now: datetime, intraday_days: int = 8) -> list[PricePoint]:
    """Made-up but believable bars: daily log-return = beta x WTI return + the ticker's own noise.

    `oil_returns` maps YYYY-MM-DD to WTI's log return; its keys set which days exist. Ends at the ticker's reference price.
    """
    ref, beta, noise = _params(symbol)
    seed = settings.get("connectors.simulator.seed", 7)
    days = sorted(oil_returns)
    rng = _rng(seed, symbol)
    rets = [beta * oil_returns[d] + rng.gauss(0, noise) for d in days]
    closes = [0.0] * len(days)
    level = math.log(ref)
    for i in range(len(days) - 1, -1, -1):
        closes[i] = level
        level -= rets[i]
    vol = max(noise, abs(beta) * 0.018)
    out: list[PricePoint] = []
    for i, d in enumerate(days):
        day = datetime.fromisoformat(d).replace(tzinfo=timezone.utc)
        start, n = _session(symbol, day)
        if start > now:
            continue
        prev = closes[i - 1] if i else closes[i] - rets[i]
        r = _rng(seed, symbol, d)
        steps = [0.0]
        for _ in range(n):
            steps.append(steps[-1] + r.gauss(0, vol / math.sqrt(n)))
        # Brownian bridge: starts at yesterday's close, lands exactly on today's.
        path = [math.exp(prev + steps[k] + (closes[i] - prev - steps[-1]) * k / n) for k in range(n + 1)]
        path = path[:max(2, min(n, int((now - start).total_seconds() // 300) + 1) + 1)]
        volume = r.uniform(0.7, 1.3) * (300_000 if symbol in FUTURES else 9_000_000)
        # The daily bar is stamped at the END of its day (finding 4a): it holds the day's close, which exists only
        # once the day is over, so under the clock cap it is visible from 23:59:59 and never during the session.
        out.append(PricePoint(symbol=symbol, ts=end_of_day(day), open=path[0], high=max(path), low=min(path), close=path[-1],
                              volume=round(volume), source="sim:1d"))
        if i >= len(days) - intraday_days:
            for k in range(len(path) - 1):
                a, b = path[k], path[k + 1]
                wick = abs(b - a) * r.uniform(0, 0.6)
                # :01 stamps, the same bucket convention as SimEquityFeed.on_price's live 5-minute bars.
                out.append(PricePoint(symbol=symbol, ts=start + timedelta(seconds=300 * k + 1), open=a, high=max(a, b) + wick,
                                      low=min(a, b) - wick, close=b, volume=round(volume / n * r.uniform(0.5, 1.5)), source="sim:5m"))
    return out


async def ensure_simulated(db: Database, symbols: list[str] | None = None, days: int = 380) -> list[str]:
    """In simulation mode, fill in any watchlist symbol that has too little history. Returns the symbols written."""
    if settings.data_mode != "simulation":
        return []
    now = utcnow()
    owned = simulator_symbols()
    await _remove_shadow_series(db, owned)
    missing = []
    for s in symbols or watchlist():
        if s in owned:
            continue        # the fleet simulator is the only writer of the traded instruments (PR #20 finding 4)
        closes = await daily_closes(db, s, days)
        if len(closes) < 20:
            missing.append(s)
    if not missing:
        return []
    known = dict(await daily_closes(db, OIL, days))
    rng = _rng(settings.get("connectors.simulator.seed", 7), "oil")
    returns: dict[str, float] = {}
    prev: float | None = None
    for back in range(days, -1, -1):
        day = now - timedelta(days=back)
        key = day.date().isoformat()
        if day.weekday() >= 5 and key not in known:
            continue
        made_up = rng.gauss(0, 0.018)
        close = known.get(key)
        returns[key] = math.log(close / prev) if close and prev else made_up
        prev = close or prev
    for s in missing:
        if s == OIL and known:
            continue  # the simulator owns WTI once it has written any
        await db.add_prices(synth_bars(s, returns, now))
    return missing


async def _remove_shadow_series(db: Database, owned: frozenset[str]) -> int:
    """One-off per process: drop the made-up ``sim:*`` rows an earlier version wrote for the simulator's own
    symbols (a second USO series next to the simulator's ``simulator:*`` rows; PR #20 finding 4). Returns rows removed."""
    global _shadow_series_removed
    if _shadow_series_removed or not owned:
        return 0
    _shadow_series_removed = True
    try:
        marks = ",".join("?" for _ in owned)
        cur = await db.conn.execute(f"DELETE FROM prices WHERE source LIKE 'sim:%' AND symbol IN ({marks})", tuple(sorted(owned)))
        await db.conn.commit()
        n = max(cur.rowcount or 0, 0)
    except Exception as e:  # noqa: BLE001
        log.debug("markets: shadow series clean-up skipped: %s", e)
        return 0
    if n:
        log.warning("markets: removed %d made-up sim:* price rows for %s (the simulator owns these symbols)", n, ", ".join(sorted(owned)))
    return n


class SimEquityFeed:
    """Keeps simulated tickers moving: every simulated WTI tick nudges the rest of the watchlist by its beta."""

    def __init__(self, db: Database):
        self.db = db
        self._oil: float | None = None
        self._bars: dict[str, PricePoint] = {}
        self._rng = random.Random()
        self._unsubscribe = None

    async def start(self) -> None:
        if self._unsubscribe is None:
            await ensure_simulated(self.db)
            self._unsubscribe = bus.subscribe("price", self.on_price)

    async def stop(self) -> None:
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None

    async def on_price(self, topic: str, p: PricePoint) -> None:
        if p.symbol != OIL or not _is_sim(p.source) or settings.data_mode != "simulation":
            return
        if (bar_seconds(p.source) or 0) >= 86400:  # a finished day, not a new tick
            return
        prev, self._oil = self._oil, p.close
        if not prev or p.close <= 0:
            return
        move = math.log(p.close / prev)
        bucket = datetime.fromtimestamp(int(p.ts.timestamp()) // 300 * 300 + 1, timezone.utc)
        updated = []
        owned = simulator_symbols()
        for s in watchlist():
            if s == OIL or s in owned:
                continue    # the simulator prices its own symbols (USO, BNO, BZ=F): no beta-derived shadow bars for them
            bar = self._bars.get(s)
            if bar is None:
                bar = await self.db.latest_price(s)
                if bar is None:
                    continue
            _, beta, noise = _params(s)
            close = bar.close * math.exp(beta * move + self._rng.gauss(0, noise / 17))
            if bar.ts == bucket:
                bar = bar.model_copy(update={"close": close, "high": max(bar.high or close, close), "low": min(bar.low or close, close)})
            else:
                bar = PricePoint(symbol=s, ts=bucket, open=bar.close, high=max(bar.close, close), low=min(bar.close, close),
                                 close=close, source="sim:5m")
            self._bars[s] = bar
            updated.append(bar)
        if updated:
            await self.db.add_prices(updated)
            for bar in updated:
                await bus.publish("price", bar)
