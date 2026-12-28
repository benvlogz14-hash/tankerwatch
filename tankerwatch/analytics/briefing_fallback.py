"""Pre-trade briefing, fallback implementation (SPEC Addendum 3, R5).

The bot must read all ship and market data before any trade or suggestion.  Donald owns the full
briefing (``tankerwatch.analytics.briefing``, with news and connector states); when that module is
not installed the bot uses this one.  Both return the **same plain dict**::

    {ready: bool, blockers: [str], sources: {feed: {status, age_s, data}}, simulated: bool, summary: str}

plus ``ts`` and ``symbol``.  Checks (thresholds from SPEC; all ages are measured against
:func:`tankerwatch.models.utcnow`, so in simulation mode they follow the simulated clock):

* AIS positions: newest position <= 30 min old and >= 50 distinct live vessels in the last hour.
* Price for the instrument: <= 30 min old during market hours, <= 1 day otherwise.
* Signal: <= 24 h old.
* Region statistics: <= 12 h old.

Anything missing or stale is a blocker; ``ready`` is True only with an empty blocker list.
"""
from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any, Optional

from ..config import settings
from ..db import Database, replay_filter_for
from ..models import clock_offset, read_cap, utcnow

log = logging.getLogger("tankerwatch.analytics.briefing_fallback")

IMPLEMENTATION = "fallback"

POSITIONS_MAX_AGE = timedelta(minutes=30)
PRICE_MAX_AGE_MARKET = timedelta(minutes=30)
PRICE_MAX_AGE_CLOSED = timedelta(days=1)
SIGNAL_MAX_AGE = timedelta(hours=24)
REGION_STATS_MAX_AGE = timedelta(hours=12)
LIVE_VESSELS_WINDOW = timedelta(hours=1)
LIVE_VESSELS_MIN = 50

#: US cash-equity session for the oil ETFs (NYSE Arca 09:30-16:00 ET) expressed in UTC as the superset of the
#: winter and summer windows, Monday-Friday.  Being generous here makes the freshness rule *stricter*.
MARKET_OPEN_UTC = time(13, 30)
MARKET_CLOSE_UTC = time(21, 0)


def in_market_hours(now: Optional[datetime] = None) -> bool:
    """True on a weekday between 13:30 and 21:00 UTC (covers the Arca session in both DST regimes)."""
    now = (now or utcnow()).astimezone(timezone.utc)
    if now.weekday() >= 5:
        return False
    return MARKET_OPEN_UTC <= now.time() < MARKET_CLOSE_UTC


def max_price_age(now: Optional[datetime] = None) -> timedelta:
    """The R5 price-freshness threshold that applies at ``now``."""
    return PRICE_MAX_AGE_MARKET if in_market_hours(now) else PRICE_MAX_AGE_CLOSED


def _age_s(ts: Optional[datetime], now: datetime) -> Optional[float]:
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return round((now - ts).total_seconds(), 1)


def _parse(s: Any) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _fmt_age(age_s: Optional[float]) -> str:
    if age_s is None:
        return "missing"
    if age_s < 120:
        return f"{age_s:.0f} s"
    if age_s < 7200:
        return f"{age_s / 60:.0f} min"
    if age_s < 2 * 86400:
        return f"{age_s / 3600:.1f} h"
    return f"{age_s / 86400:.1f} d"


async def _scalar(db: Database, sql: str, params: tuple = ()) -> Any:
    cur = await db.conn.execute(sql, params)
    row = await cur.fetchone()
    return row[0] if row else None


async def build(db: Database, symbol: str = "USO", now: Optional[datetime] = None) -> dict[str, Any]:
    """Build the briefing for ``symbol`` from stored data. Never raises for missing data (that is a blocker)."""
    now = now or utcnow()
    sym = str(symbol).upper()
    blockers: list[str] = []
    sources: dict[str, dict[str, Any]] = {}

    def record(feed: str, ts: Optional[datetime], limit: timedelta, data: dict[str, Any], label: str) -> None:
        age = _age_s(ts, now)
        ok = age is not None and age <= limit.total_seconds()
        sources[feed] = {"status": "ok" if ok else ("missing" if age is None else "stale"), "age_s": age,
                         "data": data}
        if not ok:
            blockers.append(f"{label} {'missing' if age is None else 'stale: ' + _fmt_age(age)} "
                            f"(limit {_fmt_age(limit.total_seconds())})")

    # AIS positions ------------------------------------------------------------------------------------------
    try:
        # Raw reads are capped like every db.py read: nothing after the simulated/replay clock is ever seen.
        cap = read_cap().isoformat()
        newest = _parse(await _scalar(db, "SELECT MAX(ts) FROM positions WHERE ts<=?", (cap,)))
        since = (now - LIVE_VESSELS_WINDOW).isoformat()
        live = int(await _scalar(db, "SELECT COUNT(DISTINCT mmsi) FROM positions WHERE ts>=? AND ts<=?",
                                 (since, cap)) or 0)
    except Exception as e:  # noqa: BLE001
        log.debug("positions check failed: %s", e)
        newest, live = None, 0
    record("positions", newest, POSITIONS_MAX_AGE, {"live_vessels": live, "newest_ts": newest.isoformat() if newest else None},
           "AIS positions")
    if live < LIVE_VESSELS_MIN:
        blockers.append(f"only {live} live vessels in the last hour (need >= {LIVE_VESSELS_MIN})")
        sources["positions"]["status"] = "thin" if sources["positions"]["status"] == "ok" else sources["positions"]["status"]

    # Price for the instrument ---------------------------------------------------------------------------------
    price_limit = max_price_age(now)
    try:
        pp = await db.latest_price(sym)
    except Exception as e:  # noqa: BLE001
        log.debug("price check failed: %s", e)
        pp = None
    record("price", pp.ts if pp else None, price_limit,
           {"symbol": sym, "close": pp.close if pp else None, "source": pp.source if pp else None,
            "market_hours": in_market_hours(now)}, f"price {sym}")

    # Signal ---------------------------------------------------------------------------------------------------
    try:
        sigs = await db.signals(limit=1)
    except Exception as e:  # noqa: BLE001
        log.debug("signal check failed: %s", e)
        sigs = []
    sig = sigs[-1] if sigs else None
    record("signal", sig.ts if sig else None, SIGNAL_MAX_AGE,
           {"name": sig.name, "value": sig.value, "direction": sig.direction, "strength": sig.strength,
            "components": sig.components} if sig else {}, "signal")

    # Region statistics -----------------------------------------------------------------------------------------
    try:
        cap = read_cap().isoformat()
        part, pparams = replay_filter_for(db, "replay_id", "region_stats")   # never another replay's rows
        rs_ts = _parse(await _scalar(db, f"SELECT MAX(ts) FROM region_stats WHERE ts<=? AND {part}", (cap, *pparams)))
        regions = int(await _scalar(db, f"SELECT COUNT(DISTINCT region) FROM region_stats WHERE ts=? AND {part}",
                                    (rs_ts.isoformat(), *pparams)) or 0) if rs_ts else 0
    except Exception as e:  # noqa: BLE001
        log.debug("region stats check failed: %s", e)
        rs_ts, regions = None, 0
    record("region_stats", rs_ts, REGION_STATS_MAX_AGE, {"regions": regions}, "region stats")

    simulated = settings.data_mode == "simulation" or clock_offset() != timedelta(0)
    ready = not blockers
    if ready:
        summary = (f"Briefing ready for {sym} at {now.isoformat(timespec='minutes')}: {live} live vessels, "
                   f"positions {_fmt_age(sources['positions']['age_s'])} old, {sym} {pp.close:.2f} "
                   f"({_fmt_age(sources['price']['age_s'])} old), signal {sig.direction} {sig.value:+.2f} "
                   f"strength {sig.strength:.2f} ({_fmt_age(sources['signal']['age_s'])} old), region stats "
                   f"{_fmt_age(sources['region_stats']['age_s'])} old."
                   + (" Simulated data." if simulated else ""))
    else:
        summary = f"Briefing NOT ready for {sym}: " + "; ".join(blockers) + "."
    return {"ready": ready, "blockers": blockers, "sources": sources, "simulated": simulated, "summary": summary,
            "ts": now.isoformat(), "symbol": sym, "implementation": IMPLEMENTATION}


__all__ = ["build", "in_market_hours", "max_price_age", "IMPLEMENTATION", "LIVE_VESSELS_MIN"]
