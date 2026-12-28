"""Leak check for the blind replay (docs/REPLAY-PROTOCOL.md, "Before the start", step 3).

    With the clock set to the start, Jeffrey confirms that prices, charts, ships, signals, news, the briefing
    and Findings hold nothing later than the clock. One leak means no session.

:func:`run` probes the database **through the same code paths the screens use** (``db.latest_positions``,
``analytics.markets.quotes``, ``analytics.compare.list_days``, ``ingest.news.recent``, ``analytics.briefing.build``,
``research.knowledge.recent_runs`` ...), never raw SQL alone, and reports every timestamp those reads hand back
that is later than the replay clock. A raw-SQL cross-check counts, per table, the rows *after* the clock that the
capped reads hid (``hidden_by_cap``): not a leak, but proof that the cap is doing work. ``history.replay_rows_hidden``
counts the rows other replays wrote into ``signals`` / ``region_stats`` / ``cargo`` (``replay_id`` not NULL) and
leaks when a capped read hands one of them back outside its replay.

Report::

    {"clock": iso, "clock_in_force": iso, "in_force": bool, "ok": bool, "leaks": int, "errors": int,
     "checks": [{"name", "kind": "read|info|cap", "status": "ok|leak|error|info", "ok", "newest_ts",
                 "count_after_clock", "detail", "hidden_by_cap"?}, ...]}

A check *leaks* when any returned row/timestamp is later than the clock. Research runs are informational
(their ``ts`` is when the research engine ran, not market data) **except** a run whose ``window.end`` is later
than the clock: the Findings tab would show a backtest over prices the trader has not seen yet.

Entry points: ``GET /api/sim/replay/{id}/leakcheck`` (``api_replay.py``) and
``python -m tankerwatch.leakcheck --at 2026-11-28`` (sets the clock offset, opens the configured database
read-only, exits 1 on leaks).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Optional

from .db import REPLAY_HISTORY_TABLES, Database, replay_stamp
from .models import clock_offset, read_cap, realnow, set_clock_offset, end_of_day

log = logging.getLogger("tankerwatch.leakcheck")

#: Symbols the Markets screen and the replay show by default.
SYMBOLS: tuple[str, ...] = ("USO", "BNO", "CL=F", "BZ=F")
#: Tables with a ``ts`` column that the capped reads hide rows from.
CAP_TABLES: tuple[str, ...] = ("positions", "cargo", "prices", "signals", "region_stats", "news", "aircraft")
#: Fingerprint columns per replay-partitioned table (``history.replay_rows_hidden``): what identifies a row to the
#: screens' reads, which hand back models without ``replay_id`` or ``id``.
REPLAY_KEYS: dict[str, tuple[str, ...]] = {
    "signals": ("ts", "name", "value"),
    "region_stats": ("region", "ts", "vessels", "laden_bbl"),
    "cargo": ("mmsi", "ts", "cargo_bbl", "method"),
}
#: The process clock must be within this of the requested clock for the reads to be capped where we think.
IN_FORCE_TOLERANCE = timedelta(seconds=60)
#: How far back the "latest" reads look (replayed history can be sparse; two weeks finds something).
LOOKBACK_HOURS = 24 * 14
#: HTTP routes probed when ``app_client`` is given: (name, path).
HTTP_ROUTES: tuple[tuple[str, str], ...] = (
    ("signals", "/api/signals?limit=200"),
    ("aircraft", "/api/aircraft"),
    ("news", "/api/news"),
    ("markets.watchlist", "/api/markets/watchlist"),
    ("markets.prices", "/api/markets/prices?symbol=USO&range=3m"),
    ("compare.days", "/api/compare/days?days=60"),
    ("briefing", "/api/briefing?symbol=USO"),
    ("research.runs", "/api/research/runs?limit=200"),
    # founders audit BR-6: readers the DB-level probes do not cover (dashboard, Terminal, Paper Desk, Tracker)
    ("status", "/api/status"),
    ("connectors", "/api/connectors"),
    ("logs", "/api/logs?limit=500"),
    ("prices", "/api/prices?symbol=USO&limit=50"),
    ("trading.practice", "/api/trading/practice"),
    ("trading.portfolio", "/api/trading/portfolio"),
    ("trading.orders", "/api/trading/orders"),
    ("trading.fills", "/api/trading/fills"),
    ("trading.equity", "/api/trading/equity"),
    ("trading.accounts", "/api/trading/accounts"),
    ("trading.briefing", "/api/trading/briefing?symbol=USO"),
    ("cargo.summary", "/api/cargo/summary"),
    ("fleet.regions", "/api/fleet/regions"),
    ("vessels", "/api/vessels"),
    ("signals.features", "/api/signals/features"),
    ("compare", "/api/compare"),
    ("sim.status", "/api/sim/status"),
    ("sim.replay.status", "/api/sim/replay/status"),
    ("research.summary", "/api/research/summary"),
)
#: HTTP routes whose stamps are when the research engine *ran* (wall clock), not market data: informational, like
#: the ``research.*`` DB probes (a run whose ``window.end`` is past the clock is caught by ``research.runs``).
HTTP_INFO_ROUTES: frozenset[str] = frozenset({"research.runs", "research.summary"})
_TS_KEYS = frozenset({"ts", "quote_ts", "bar_ts", "date", "day", "last_report_ts", "clock", "latest_ts",
                      "last_message_at", "updated_at", "latest", "newest_ts", "as_of"})


# ----------------------------------------------------------------------------------------------- helpers
def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return _aware(dt).astimezone(timezone.utc).isoformat()


def to_ts(value: Any) -> Optional[datetime]:
    """A timestamp from whatever a read returned: datetime, date, ISO string, ``YYYY-MM-DD``, epoch ms/s."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return _aware(value)
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time(), timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        v = float(value)
        if v > 1e11:                       # epoch milliseconds (chart bars)
            v /= 1000.0
        if 1e8 < v < 1e10:
            return datetime.fromtimestamp(v, timezone.utc)
        return None
    if isinstance(value, str):
        s = value.strip()
        if len(s) < 10:
            return None
        try:
            if len(s) == 10:
                return datetime.combine(date.fromisoformat(s), datetime.min.time(), timezone.utc)
            return _aware(datetime.fromisoformat(s.replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def parse_clock(value: Any) -> datetime:
    """``YYYY-MM-DD`` (start of that UTC day) or an ISO datetime; a datetime passes through."""
    if isinstance(value, datetime):
        return _aware(value)
    ts = to_ts(value)
    if ts is None:
        raise ValueError(f"not a date or datetime: {value!r}")
    return ts


def _walk_ts(obj: Any, out: list[datetime], depth: int = 0) -> None:
    """Collect every timestamp-shaped value under a timestamp-like key (and chart bar ``t`` epoch ms)."""
    if depth > 12:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in _TS_KEYS or k == "t":
                ts = to_ts(v)
                if ts is not None:
                    out.append(ts)
            if isinstance(v, (dict, list)):
                _walk_ts(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _walk_ts(v, out, depth + 1)


class _Report:
    """Builds the check list against one clock."""

    def __init__(self, clock: datetime, in_force: bool) -> None:
        self.clock = clock
        self.in_force = in_force
        self.checks: list[dict[str, Any]] = []

    def limit(self) -> datetime:
        """Newest timestamp that is legitimately visible right now.

        While the replay clock is in force it may have moved on since ``clock`` was read (a free-running
        replay), so anything up to the current ``read_cap()`` was legitimately visible at the moment of the
        read. When the clock is *not* in force, ``read_cap()`` is the wall clock and would hide every leak,
        so the requested clock is the only limit that means anything.
        """
        return max(self.clock, read_cap()) if self.in_force else self.clock

    def add(self, name: str, kind: str, stamps: Iterable[Optional[datetime]], detail: str = "",
            leaked: Optional[Iterable[datetime]] = None, **extra: Any) -> dict[str, Any]:
        """``leaked``: stamps of rows that count as leaks whatever their time (another replay's rows)."""
        limit = self.limit()
        stamps_ = [s for s in stamps if s is not None]
        after = [s for s in stamps_ if s > limit] + [s for s in (leaked or []) if s is not None]
        newest = max(stamps_) if stamps_ else None
        if kind == "read":
            status = "leak" if after else "ok"
        elif kind == "cap":
            status = "ok"
        else:
            status = "info"
        if after and kind != "read":
            # informational reads may legitimately carry later stamps (research run times); say so
            detail = (detail + " " if detail else "") + f"{len(after)} stamp(s) later than the clock (informational, not a leak)."
        check = {"name": name, "kind": kind, "status": status, "ok": status != "leak",
                 "newest_ts": _iso(newest) if newest else None, "count_after_clock": len(after),
                 "detail": detail.strip(), **extra}
        if after and kind == "read":
            check["after_clock"] = [_iso(s) for s in sorted(after)[-5:]]
        self.checks.append(check)
        return check

    def error(self, name: str, kind: str, exc: BaseException) -> dict[str, Any]:
        check = {"name": name, "kind": kind, "status": "error", "ok": False, "newest_ts": None,
                 "count_after_clock": 0, "detail": f"could not be read: {type(exc).__name__}: {exc}"}
        self.checks.append(check)
        log.warning("leakcheck %s: %s: %s", name, type(exc).__name__, exc)
        return check

    async def probe(self, name: str, kind: str, fn: Callable[[], Awaitable[tuple[list[Any], str, dict[str, Any]]]]) -> None:
        """Run one probe; ``fn`` returns ``(stamps, detail, extra)``. Any exception becomes an ``error`` check."""
        try:
            stamps, detail, extra = await fn()
        except Exception as e:  # noqa: BLE001 - one broken probe must not hide the others
            self.error(name, kind, e)
            return
        self.add(name, kind, [to_ts(s) for s in stamps], detail, **extra)

    def result(self, clock_in_force: datetime) -> dict[str, Any]:
        leaks = sum(c["status"] == "leak" for c in self.checks)
        errors = sum(c["status"] == "error" for c in self.checks)
        return {"clock": _iso(self.clock), "clock_in_force": _iso(clock_in_force), "in_force": self.in_force,
                "ok": leaks == 0 and errors == 0, "leaks": leaks, "errors": errors,
                "checked_at_real": _iso(realnow()), "checks": self.checks}


# ----------------------------------------------------------------------------------------------- probes
async def _table_exists(db: Any, table: str) -> bool:
    cur = await db.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,))
    return (await cur.fetchone()) is not None


async def _count_after(db: Any, table: str, clock: datetime) -> int:
    cur = await db.conn.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE ts > ?", (_iso(clock),))
    r = await cur.fetchone()
    return int(r["n"] if r is not None and r["n"] is not None else 0)


async def _some_mmsis(db: Any, positions: list[Any], n: int = 3) -> list[int]:
    seen = sorted({int(p.mmsi) for p in positions})[:n]
    if seen:
        return seen
    cur = await db.conn.execute("SELECT DISTINCT mmsi FROM positions ORDER BY mmsi LIMIT ?", (n,))
    return [int(r["mmsi"]) for r in await cur.fetchall()]


async def _probe_ships(db: Any, rep: _Report, mmsis: Optional[Iterable[int]], hours: float) -> None:
    positions: list[Any] = []

    async def latest() -> tuple[list[Any], str, dict[str, Any]]:
        nonlocal positions
        positions = await db.latest_positions(max_age_hours=hours)
        return [p.ts for p in positions], f"{len(positions)} vessels with a position in the last {hours:g} h.", {}
    await rep.probe("ships.latest_positions", "read", latest)

    async def track() -> tuple[list[Any], str, dict[str, Any]]:
        ids = list(mmsis) if mmsis else await _some_mmsis(db, positions)
        stamps: list[Any] = []
        for m in ids:
            stamps.extend(p.ts for p in await db.track(int(m), hours=hours, newest=True))
        return stamps, f"tracks of {len(ids)} vessel(s) ({', '.join(str(i) for i in ids)}): {len(stamps)} fixes.", {"mmsis": ids}
    await rep.probe("ships.track", "read", track)

    async def statics() -> tuple[list[Any], str, dict[str, Any]]:
        rows = await db.list_vessels(limit=5000)
        return [v.updated_at for v in rows], (f"{len(rows)} vessel statics; reference data, deliberately uncapped "
                                               "(docs/REPLAY.md): dimensions and class only, no history."), {}
    await rep.probe("ships.statics", "info", statics)

    async def cargo() -> tuple[list[Any], str, dict[str, Any]]:
        rows = await db.latest_cargo()
        return [c.ts for c in rows.values()], f"latest cargo estimate for {len(rows)} vessels.", {}
    await rep.probe("ships.cargo", "read", cargo)


async def _probe_markets(db: Any, rep: _Report, symbols: Iterable[str]) -> None:
    syms = [str(s).upper() for s in symbols]

    async def latest_price() -> tuple[list[Any], str, dict[str, Any]]:
        stamps, found = [], []
        for s in syms:
            p = await db.latest_price(s)
            if p is not None:
                stamps.append(p.ts)
                found.append(s)
        return stamps, f"db.latest_price for {', '.join(found) or 'no symbol'}.", {}
    await rep.probe("markets.latest_price", "read", latest_price)

    async def daily() -> tuple[list[Any], str, dict[str, Any]]:
        stamps = []
        for s in syms:
            stamps.extend(p.ts for p in await db.daily_closes(s))
        return stamps, f"db.daily_closes over {len(syms)} symbols: {len(stamps)} days.", {}
    await rep.probe("markets.daily_closes", "read", daily)

    from .analytics import markets as mk

    async def quotes() -> tuple[list[Any], str, dict[str, Any]]:
        rows = await mk.quotes(db, syms)
        return [r.get("ts") for r in rows], (f"Markets screen watchlist (analytics.markets.quotes) for {len(rows)} symbols; "
                                             "this read admits rows up to 5 min past the clock."), {}
    await rep.probe("markets.screen.quotes", "read", quotes)

    async def price_range() -> tuple[list[Any], str, dict[str, Any]]:
        stamps, n = [], 0
        for s in syms:
            for rng in ("1w", "3m"):
                out = await mk.price_range(db, s, rng)
                bars = out.get("bars") or []
                n += len(bars)
                stamps.extend(b.get("t") for b in bars)
                for band in out.get("signal_bands") or []:
                    stamps.append(band.get("start"))
        return stamps, f"Markets chart (analytics.markets.price_range, 1w + 3m) over {len(syms)} symbols: {n} bars.", {}
    await rep.probe("markets.screen.price_range", "read", price_range)

    async def screen_daily() -> tuple[list[Any], str, dict[str, Any]]:
        stamps = []
        for s in syms:
            stamps.extend(d for d, _ in await mk.daily_closes(db, s, 400))
        return stamps, f"analytics.markets.daily_closes (sparklines, Compare returns) over {len(syms)} symbols: {len(stamps)} days.", {}
    await rep.probe("markets.screen.daily_closes", "read", screen_daily)


async def _probe_signals(db: Any, rep: _Report) -> None:
    async def latest() -> tuple[list[Any], str, dict[str, Any]]:
        rows = await db.signals(limit=500)
        return [s.ts for s in rows], f"db.signals: {len(rows)} rows (Signals screen + /api/signals).", {}
    await rep.probe("signals.latest", "read", latest)

    async def region_stats() -> tuple[list[Any], str, dict[str, Any]]:
        rows = await db.region_stats(limit=5000)
        return [r.ts for r in rows], f"db.region_stats: {len(rows)} rows (fleet totals).", {}
    await rep.probe("signals.region_stats", "read", region_stats)

    from .analytics import compare

    async def compare_days() -> tuple[list[Any], str, dict[str, Any]]:
        days = await compare.list_days(db, days=60)
        stamps: list[Any] = []
        for d in days:
            has_data = d.get("return_pct") is not None or d.get("tag") is not None or any(
                v is not None for v in (d.get("metrics") or {}).values())
            if has_data:
                stamps.append(d.get("date"))
        series = await compare.load_metrics(db, list(compare.METRICS), compare._since(60))
        buckets = 0
        for metric_series in series.values():
            for day, by_minute in metric_series.items():
                day_dt = to_ts(day)
                if day_dt is None:
                    continue
                for minute in by_minute:
                    buckets += 1
                    stamps.append(day_dt + timedelta(minutes=int(minute)))
        return stamps, (f"Compare screen (analytics.compare.list_days: {len(days)} days with data; load_metrics: "
                        f"{buckets} hourly buckets). A bucket is a leak when it starts after the clock."), {}
    await rep.probe("signals.compare_days", "read", compare_days)


async def _probe_news(db: Any, rep: _Report, hours: float = 48) -> None:
    async def recent() -> tuple[list[Any], str, dict[str, Any]]:
        if not await _table_exists(db, "news"):
            return [], "no news table in this database (the reader has never run).", {"stories": 0}
        from .ingest import news
        rows = await news.recent(db, hours)
        cur = await db.conn.execute("SELECT COUNT(*) AS n FROM news WHERE ts<=? AND ts>?",
                                    (_iso(rep.clock), _iso(rep.clock - timedelta(hours=hours))))
        due = int((await cur.fetchone())["n"])
        shown_due = sum(1 for r in rows if (to_ts(r.get("ts")) or rep.clock) <= rep.clock)
        detail = f"News screen (ingest.news.recent, {hours:g} h): {len(rows)} stories shown."
        if due and shown_due < due:
            detail += (f" {due - shown_due} of the {due} stories from the {hours:g} h before the replay clock are not shown: "
                       "the reader filters by the wall clock (realnow), not the replay clock.")
        return [r.get("ts") for r in rows], detail, {"stories": len(rows)}
    await rep.probe("news.recent", "read", recent)


async def _probe_briefing(db: Any, rep: _Report, symbol: str = "USO") -> None:
    from .analytics import briefing

    async def build() -> tuple[list[Any], str, dict[str, Any]]:
        out = await briefing.build(db, symbol)
        stamps: list[Any] = []
        per_source: dict[str, Optional[str]] = {}
        # 1. the raw reads behind every source, exactly as build() calls them (each returns its 'ts')
        reader_cls = getattr(briefing, "_Reader", None)
        if reader_cls is not None:
            c = reader_cls(db, symbol)
            specs: list[tuple[str, Callable[[], Awaitable[dict[str, Any]]]]] = [
                ("positions", c.positions), ("cargo", c.cargo), ("regions", c.regions), ("aircraft", c.aircraft),
                ("weather", c.weather), ("instrument_price", lambda: c.price(symbol)), ("wti_price", lambda: c.price("CL=F")),
                ("brent_price", lambda: c.price("BZ=F")), ("signal", c.signal), ("eia", c.eia), ("news", c.news)]
            for name, fn in specs:
                try:
                    r = await fn()
                except Exception:  # noqa: BLE001 - Missing or a broken source: the briefing reports it, nothing to stamp
                    per_source[name] = None
                    continue
                ts = to_ts(r.get("ts"))
                per_source[name] = _iso(ts) if ts else None
                stamps.append(ts)
                for h in (r.get("data") or {}).get("headlines") or []:
                    stamps.append(h.get("ts"))
        # 2. what the briefing itself exposes
        for s in out.get("sources") or []:
            data = s.get("data") or {}
            if isinstance(data, dict):
                stamps.append(data.get("quote_ts"))
                for h in data.get("headlines") or []:
                    if isinstance(h, dict):
                        stamps.append(h.get("ts"))
        ok_n = sum(1 for s in out.get("sources") or [] if s.get("status") == "ok")
        detail = (f"analytics.briefing.build({symbol}): ready={out.get('ready')}, {ok_n}/{len(out.get('sources') or [])} sources ok; "
                  f"briefing ts {out.get('ts')}.")
        if out.get("blockers"):
            detail += " Blockers: " + "; ".join(str(b) for b in out["blockers"][:4]) + "."
        later = {k: v for k, v in per_source.items() if v and (to_ts(v) or rep.clock) > rep.limit()}
        if later:
            detail += " Sources dated after the clock: " + ", ".join(f"{k}={v}" for k, v in later.items()) + "."
        return stamps, detail, {"ready": bool(out.get("ready")), "sources": per_source}
    await rep.probe("briefing", "read", build)


async def _probe_research(rep: _Report, data_dir: Optional[str | Path]) -> None:
    from .research import knowledge

    async def summary() -> tuple[list[Any], str, dict[str, Any]]:
        s = knowledge.summary(data_dir)
        return [s.get("last_report_ts")], (f"research summary (knowledge.summary): available={s.get('available')}, "
                                           f"runs={s.get('runs')}. Report time is when the engine ran, not market data."), {}
    await rep.probe("research.summary", "info", summary)

    async def runs() -> tuple[list[Any], str, dict[str, Any]]:
        rows = knowledge.recent_runs(limit=1000, data_dir=data_dir)
        window_ends: list[Any] = []
        run_ts: list[datetime] = []
        offenders: list[str] = []
        for r in rows:
            w = r.get("window") or {}
            end = to_ts(w.get("end"))
            if end is not None:
                window_ends.append(end)
                if end > rep.limit():
                    offenders.append(str(r.get("run_id") or "?"))
            ts = to_ts(r.get("ts") or r.get("generated_at"))
            if ts is not None:
                run_ts.append(ts)
        newest_run = _iso(max(run_ts)) if run_ts else None
        detail = (f"Findings tab (knowledge.recent_runs): {len(rows)} runs, newest run ts {newest_run} (informational). "
                  f"A run whose window.end is later than the clock reveals future prices: {len(offenders)} such run(s)")
        detail += (": " + ", ".join(offenders[:5]) + ".") if offenders else "."
        return window_ends, detail, {"runs": len(rows), "newest_run_ts": newest_run, "window_end_after_clock": offenders[:20]}
    await rep.probe("research.runs", "read", runs)


async def _probe_aircraft(db: Any, rep: _Report, hours: float) -> None:
    async def latest() -> tuple[list[Any], str, dict[str, Any]]:
        rows = await db.list_aircraft(max_age_minutes=hours * 60)
        return [a.ts for a in rows], f"db.list_aircraft: {len(rows)} aircraft in the last {hours:g} h.", {}
    await rep.probe("aircraft.latest", "read", latest)

    async def history() -> tuple[list[Any], str, dict[str, Any]]:
        rows = await db.aircraft_count_history()
        return [ts for ts, _ in rows], f"db.aircraft_count_history: {len(rows)} counts.", {}
    await rep.probe("aircraft.count_history", "read", history)


async def _probe_daily_bars(db: Any, rep: _Report, days: int = 14) -> None:
    """Donald's gap (b): a ``:1d`` bar whose trading day is not over at the clock is a leak whatever its stamp.

    Daily bars are stored at 23:59:59 of their day (finding 4a); a midnight-stamped survivor dated the clock's own
    day would pass the ``ts <= clock`` cap while holding a close from the trader's future. The stamp checked is the
    END of the bar's day, so the ordinary "later than the clock" rule catches it."""
    async def one() -> tuple[list[Any], str, dict[str, Any]]:
        since = _iso(rep.limit() - timedelta(days=days))
        cur = await db.conn.execute("SELECT symbol, ts, source FROM prices WHERE source LIKE '%:1d' AND ts<=? AND ts>=?",
                                    (_iso(rep.limit()), since))
        rows = await cur.fetchall()
        ends = [end_of_day(to_ts(r["ts"])) for r in rows]
        bad = [(r["symbol"], r["ts"], r["source"]) for r, e in zip(rows, ends) if e > rep.limit()]
        detail = f"{len(rows)} daily bar(s) at or before the clock in the last {days} days; {len(bad)} whose day is not over."
        if bad:
            detail += " First: " + ", ".join(f"{sym} {ts} ({src})" for sym, ts, src in bad[:3])
        return ends, detail, {"bars": len(rows), "day_not_over": len(bad)}
    await rep.probe("prices.daily_bar_day_over", "read", one)


async def _probe_score(db: Any, rep: _Report) -> None:
    """Donald's gap (a): ``/score`` on a running replay is checked BY VALUE, since a future close carries no late
    stamp. The benchmark's ``last_close`` must equal the last stored close of its symbol at or before the clock,
    ``window.as_of`` must not pass the clock, and no timestamp anywhere in the payload may either."""
    try:
        from . import replay
        session = replay.active()
    except Exception:  # noqa: BLE001
        session = None
    if session is None:
        rep.add("score.by_value", "info", [], "no replay is running; nothing to score.")
        return

    async def one() -> tuple[list[Any], str, dict[str, Any]]:
        score = await session.score()
        stamps: list[datetime] = []
        _walk_ts(score, stamps)
        bench = score.get("benchmark_uso") or {}
        sym = bench.get("symbol") or "USO"
        cur = await db.conn.execute("SELECT close, ts FROM prices WHERE symbol=? AND ts<=? ORDER BY ts DESC LIMIT 1",
                                    (sym, _iso(rep.limit())))
        row = await cur.fetchone()
        expected = float(row["close"]) if row else None
        got = bench.get("last_close")
        extra = {"benchmark_symbol": sym, "last_close": got, "expected_last_close": expected,
                 "final": score.get("final"), "as_of": (score.get("window") or {}).get("as_of")}
        if got is not None and expected is not None and abs(float(got) - expected) > 1e-6:
            # value from a bar the trader has not seen: report it as a stamp after the clock so it counts as a leak
            cur = await db.conn.execute("SELECT ts FROM prices WHERE symbol=? AND ABS(close-?)<1e-6 AND ts>? ORDER BY ts LIMIT 1",
                                        (sym, float(got), _iso(rep.limit())))
            later = await cur.fetchone()
            stamps.append(to_ts(later["ts"]) if later else rep.limit() + timedelta(seconds=1))
            return stamps, f"benchmark last_close {got} is not the close at the clock ({expected}); it comes from a later bar.", extra
        if got is None:
            return stamps, f"benchmark not entered yet (it buys at the first bar after the start hold); {len(stamps)} timestamps in the payload.", extra
        return stamps, f"benchmark last_close {got} equals the close at the clock; {len(stamps)} timestamps in the payload.", extra
    await rep.probe("score.by_value", "read", one)


async def _probe_replay_rows(db: Any, rep: _Report) -> None:
    """``history.replay_rows_hidden``: rows another replay wrote into ``signals`` / ``region_stats`` / ``cargo``
    (``replay_id`` not NULL and not the running replay's) must not come back from the capped reads
    (``db.signals``, ``db.region_stats``, ``db.latest_cargo``, ``db.cargo_history``). A row is matched by its
    :data:`REPLAY_KEYS` fingerprint; a fingerprint a visible row (history or this replay) shares is not a leak."""
    name = "history.replay_rows_hidden"
    try:
        current = replay_stamp()
        have = getattr(db, "_replay_tables", frozenset(REPLAY_HISTORY_TABLES))
        hidden: dict[str, int] = {}
        leaked_rows: dict[str, int] = {}
        leaked_stamps: list[datetime] = []
        missing = [t for t in REPLAY_HISTORY_TABLES if t not in have]
        cap = _iso(rep.limit())
        for table in REPLAY_HISTORY_TABLES:
            if table in missing or not await _table_exists(db, table):
                continue
            keys = REPLAY_KEYS[table]
            cols = ", ".join(keys)
            cur = await db.conn.execute(
                f"SELECT {cols} FROM {table} WHERE ts<=? AND replay_id IS NOT NULL AND replay_id IS NOT ?", (cap, current))
            foreign = {tuple(r[k] for k in keys) for r in await cur.fetchall()}
            hidden[table] = len(foreign)
            if not foreign:
                leaked_rows[table] = 0
                continue
            cur = await db.conn.execute(
                f"SELECT {cols} FROM {table} WHERE ts<=? AND (replay_id IS NULL OR replay_id IS ?)", (cap, current))
            visible = {tuple(r[k] for k in keys) for r in await cur.fetchall()}
            foreign_only = foreign - visible
            returned: set[tuple] = set()
            if table == "signals":
                for sg in await db.signals(limit=1_000_000):
                    returned.add((_iso(sg.ts), sg.name, sg.value))
            elif table == "region_stats":
                for rs in await db.region_stats(limit=1_000_000):
                    returned.add((rs.region, _iso(rs.ts), rs.vessels, rs.laden_bbl))
            else:
                for c in (await db.latest_cargo()).values():
                    returned.add((c.mmsi, _iso(c.ts), c.cargo_bbl, c.method))
                for mmsi in sorted({f[0] for f in foreign_only})[:20]:
                    for c in await db.cargo_history(int(mmsi), limit=1_000_000):
                        returned.add((c.mmsi, _iso(c.ts), c.cargo_bbl, c.method))
            got = returned & foreign_only
            leaked_rows[table] = len(got)
            for f in got:
                ts = to_ts(f[keys.index("ts")])
                leaked_stamps.append(ts if ts is not None else rep.clock)
        total = sum(hidden.values())
        detail = (f"{total} row(s) written by other replays (replay_id not NULL"
                  + (f", not {current}" if current else "") + f"): {hidden}; the capped reads returned {sum(leaked_rows.values())} of them.")
        if missing:
            detail += f" No replay_id column in {missing} (database from an older build: not partitioned)."
        rep.add(name, "read", [], detail, leaked=leaked_stamps, hidden_replay_rows=hidden, leaked_replay_rows=leaked_rows,
                current_replay=current)
    except Exception as e:  # noqa: BLE001
        rep.error(name, "read", e)


async def _probe_caps(db: Any, rep: _Report) -> None:
    for table in CAP_TABLES:
        try:
            if not await _table_exists(db, table):
                rep.add(f"cap.{table}", "cap", [], "table absent.", hidden_by_cap=0)
                continue
            n = await _count_after(db, table, rep.clock)
            rep.add(f"cap.{table}", "cap", [], f"{n} row(s) with ts > clock that the capped reads hide.", hidden_by_cap=n)
        except Exception as e:  # noqa: BLE001
            rep.error(f"cap.{table}", "cap", e)


async def _probe_http(rep: _Report, client: Any) -> None:
    for name, path in HTTP_ROUTES:
        async def one(path: str = path) -> tuple[list[Any], str, dict[str, Any]]:
            resp = client.get(path)
            if asyncio.iscoroutine(resp) or hasattr(resp, "__await__"):
                resp = await resp
            status = getattr(resp, "status_code", None)
            if status != 200:
                return [], f"GET {path} -> {status} (not installed or refused; nothing to compare).", {"http_status": status}
            body = resp.json()
            stamps: list[datetime] = []
            _walk_ts(body, stamps)
            return stamps, f"GET {path}: {len(stamps)} timestamps in the response.", {"http_status": status}
        await rep.probe(f"http.{name}", "info" if name in HTTP_INFO_ROUTES else "read", one)


# ----------------------------------------------------------------------------------------------- entry point
async def run(db: Any, clock: datetime | str, *, app_client: Any = None, symbols: Iterable[str] = SYMBOLS,
              mmsis: Optional[Iterable[int]] = None, data_dir: Optional[str | Path] = None,
              hours: float = LOOKBACK_HOURS, set_clock: bool = False) -> dict[str, Any]:
    """Probe every screen's reads at ``clock`` and report what is later than it (module docstring).

    ``set_clock=True`` puts the process clock at ``clock`` for the duration (the CLI); the API leaves it to the
    running replay, which owns the clock. When the process clock is **not** within a minute of ``clock`` the
    report says so with a ``clock.in_force`` leak: the reads are capped somewhere else, so nothing else it says
    can be trusted to describe the replay.
    """
    clock = parse_clock(clock)
    prior = clock_offset()
    if set_clock:
        set_clock_offset(clock - realnow())
    try:
        cap0 = read_cap()
        in_force = abs(cap0 - clock) <= IN_FORCE_TOLERANCE
        rep = _Report(clock, in_force)
        if not in_force:
            rep.add("clock.in_force", "read", [cap0],
                    f"the process clock is {_iso(cap0)}, not the replay clock {_iso(clock)}: every read is capped at the "
                    "process clock. Start the replay (or run the CLI with --at) before checking.")
        await _probe_ships(db, rep, mmsis, hours)
        await _probe_markets(db, rep, symbols)
        await _probe_signals(db, rep)
        await _probe_news(db, rep)
        await _probe_briefing(db, rep, next(iter(symbols), "USO"))
        await _probe_research(rep, data_dir)
        await _probe_aircraft(db, rep, hours)
        await _probe_daily_bars(db, rep)
        await _probe_score(db, rep)
        if app_client is not None:
            await _probe_http(rep, app_client)
        await _probe_replay_rows(db, rep)
        await _probe_caps(db, rep)
        return rep.result(read_cap())
    finally:
        if set_clock:
            set_clock_offset(prior)


def summarize(report: dict[str, Any]) -> str:
    """One line per check, for the terminal."""
    verdict = ("OK - nothing later than the clock" if report["ok"]
               else f"{report['leaks']} leak(s), {report['errors']} error(s)")
    lines = [f"leak check at {report['clock']} (process clock {report['clock_in_force']}): {verdict}"]
    for c in report["checks"]:
        mark = {"ok": "ok  ", "leak": "LEAK", "error": "ERR ", "info": "info"}[c["status"]]
        extra = f" hidden_by_cap={c['hidden_by_cap']}" if "hidden_by_cap" in c else ""
        if "hidden_replay_rows" in c:
            extra += f" hidden_replay_rows={sum(c['hidden_replay_rows'].values())}"
        newest = f" newest={c['newest_ts']}" if c.get("newest_ts") else ""
        after = f" after_clock={c['count_after_clock']}" if c.get("count_after_clock") else ""
        lines.append(f"  {mark} {c['name']:<28}{newest}{after}{extra}  {c['detail']}")
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------------- CLI
class ReadOnlyDatabase(Database):
    """An existing SQLite file opened read-only (URI ``mode=ro``) behind the :class:`~tankerwatch.db.Database`
    API, so the CLI can probe the configured database without touching it (no schema script, no migration)."""

    async def connect(self) -> "Database":
        import aiosqlite
        if self._conn is None:
            if not self.path.exists():
                raise FileNotFoundError(f"no database at {self.path}")
            self._conn = await aiosqlite.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)
            self._conn.row_factory = aiosqlite.Row
            await self._detect_replay_columns()   # an unmigrated file has no replay_id: reads then use no partition
        return self


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m tankerwatch.leakcheck",
                                description="Blind-replay leak check: is anything later than the replay clock visible?")
    p.add_argument("--at", required=True, help="the replay clock: YYYY-MM-DD (start of that UTC day) or an ISO datetime")
    p.add_argument("--db", default=None, help="SQLite file (default: the configured data_mode's file, opened read-only)")
    p.add_argument("--mode", default=None, help="data mode whose file to open (simulation | live | hybrid)")
    p.add_argument("--data-dir", default=None, help="override app.data_dir (database folder and research files)")
    p.add_argument("--symbols", default=",".join(SYMBOLS), help="comma list of symbols to probe")
    p.add_argument("--mmsi", action="append", type=int, default=None, help="vessel(s) whose track to probe (repeatable)")
    p.add_argument("--hours", type=float, default=LOOKBACK_HOURS, help="lookback of the 'latest' reads in hours")
    p.add_argument("--json", action="store_true", help="print the full report as JSON instead of the summary")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        clock = parse_clock(args.at)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    from .config import settings
    if args.data_dir:
        settings.data.setdefault("app", {})["data_dir"] = str(Path(args.data_dir))
    if args.mode:
        settings.data["data_mode"] = str(args.mode).lower()
    if args.db:
        path = Path(args.db)
    else:
        from .db import db_path_for_mode
        path = db_path_for_mode(args.mode or settings.data_mode, args.data_dir)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] or list(SYMBOLS)

    async def go() -> dict[str, Any]:
        db = ReadOnlyDatabase(path)
        await db.connect()
        try:
            return await run(db, clock, symbols=symbols, mmsis=args.mmsi, data_dir=args.data_dir, hours=args.hours,
                             set_clock=True)
        finally:
            await db.close()

    try:
        report = asyncio.run(go())
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    report["database"] = str(path)
    print(json.dumps(report, indent=2, default=str) if args.json else summarize(report) + f"\n  database: {path}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())


__all__ = ["run", "summarize", "parse_clock", "to_ts", "main", "build_parser", "ReadOnlyDatabase", "SYMBOLS", "CAP_TABLES"]
