"""Pre-trade briefing: reads everything the app collects and says whether it is there and fresh enough to rely on.

The founders' rule is that all ship data and all market data are read before any trade is entered or suggested.
:func:`build` only reads the database. It describes the data and never recommends a trade. ``ready`` is true only
when every required source is ``ok``.

Clocks: rows the simulator wrote (and rows the app stamps itself) are aged against ``utcnow()``, which follows the
simulated clock. Real prices, EIA data and news carry real times and are aged against ``realnow_capped()``: the wall
clock, but never past the app clock, so during a replay (SPEC "Replay training mode", docs/REPLAY.md) they are aged
against the replay clock too. A row dated later than its clock is ignored and never counts as fresh. Every read has
an upper bound from :meth:`_Reader.upto`; while the app clock is behind real time (a replay) that bound is exactly
``models.read_cap()``, with no slack, so nothing after the replay clock reaches the briefing.

Prices: only hours when the market was open count against the limit. ``limit_s`` is ``PRICE_OPEN_LIMIT_S`` plus
the closed time since the quote, so Friday's last quote is fine all weekend and goes stale half an hour after the
market reopens without a new one. A feed that died at midday on Friday is still stale on Sunday.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock_time
from functools import lru_cache
from typing import Any, Awaitable, Callable, Optional
from zoneinfo import ZoneInfo

from dateutil.easter import easter

from ..config import settings
from ..db import Database, _dt, _iso, replay_filter_for
from ..models import clock_offset, read_cap, realnow, realnow_capped, utcnow
from .signals import FEATURE_LABELS, FEATURES, GLOBAL_REGION, SIGNAL_NAME

log = logging.getLogger("tankerwatch.briefing")

HOUR, DAY = 3600.0, 86400.0
FUTURE_SLACK = timedelta(minutes=2)       # clock differences between feeds; anything later is ignored
SHIP_WINDOW = timedelta(hours=48)         # same window as the fleet statistics
CHANGE_TOLERANCE = timedelta(hours=24)    # how far from "24 h ago" the comparison row may be (a replay hold sits at
                                          # 23:59:59 while the backfill's daily region rows sit at 00:00: PR #20)
NEWS_HOURS = 48
MIN_SHIPS = 50                            # fewer ships than this recently and the fleet picture means little (SPEC R5)

#: Age limit in seconds on real data.
LIMITS_S: dict[str, float] = {
    "positions": 0.5 * HOUR,              # the AIS feed is continuous (SPEC R5: 30 min)
    "cargo": 2 * HOUR,                    # follows positions, at most one estimate per ship per 10 min
    "regions": 1 * HOUR,                  # recomputed every 10 min
    "signal": 3 * HOUR,                   # recomputed every hour
    "aircraft": 0.5 * HOUR,               # polled every minute
    "weather": 2 * HOUR,                  # polled every 30 min
}
#: Limits while the simulator drives the clock: (simulated seconds, real seconds). The larger one applies, because
#: at x60 an hour passes every second and the simulator only writes a price every 10 real seconds.
SIM_LIMITS_S: dict[str, tuple[float, float]] = {
    "positions": (6 * HOUR, 5), "cargo": (6 * HOUR, 5), "regions": (12 * HOUR, 15), "signal": (48 * HOUR, 45),
    "aircraft": (6 * HOUR, 15), "weather": (2 * HOUR, 0), "price": (24 * HOUR, 30),
}
PRICE_OPEN_LIMIT_S = 0.5 * HOUR           # 5 min bars, polled every 5 min, on a feed delayed up to 15 min
EIA_LIMITS_S = {"US_CRUDE_STOCKS_KBBL": 14 * DAY,                      # weekly, published 5 to 6 days after the week ends
                "WTI_SPOT": 8 * DAY, "BRENT_SPOT": 8 * DAY}            # daily, published about a week in arrears

NY = ZoneInfo("America/New_York")


class Missing(Exception):
    """A source has nothing usable; the message is the plain-English reason."""


# ---- market hours ----
@lru_cache(maxsize=64)
def _holidays(year: int) -> tuple[frozenset[date], frozenset[date], frozenset[date]]:
    """(full closures for everyone, days only stocks and funds are shut, early closes). Approximate for futures."""
    def nth(month: int, weekday: int, n: int) -> date:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))

    def observed(month: int, day: int) -> date:
        d = date(year, month, day)
        return d + timedelta(days={5: -1, 6: 1}.get(d.weekday(), 0))

    new_year = date(year, 1, 1)
    full = {easter(year) - timedelta(days=2), observed(12, 25)}
    if new_year.weekday() != 5:           # a Saturday New Year's Day is not made up on the Friday
        full.add(observed(1, 1))
    memorial = date(year, 5, 31) - timedelta(days=date(year, 5, 31).weekday())
    funds = {nth(1, 0, 3), nth(2, 0, 3), memorial, observed(6, 19), observed(7, 4), nth(9, 0, 1), nth(11, 3, 4)}
    early = {date(year, 7, 3), date(year, 12, 24), nth(11, 3, 4) + timedelta(days=1)}
    return frozenset(full), frozenset(funds), frozenset(early)


def _session(day: date, futures: bool) -> Optional[tuple[datetime, datetime]]:
    """Trading hours of trade date ``day`` in UTC. Futures open at 18:00 New York time the evening before."""
    full, funds, early = _holidays(day.year)
    if day.weekday() >= 5 or day in full or (day in funds and not futures):
        return None
    short = day in early or day in funds
    if futures:
        start, end = (day - timedelta(days=1), clock_time(18)), (day, clock_time(13, 30) if short else clock_time(17))
    else:
        start, end = (day, clock_time(9, 30)), (day, clock_time(13) if short else clock_time(16))
    a, b = (datetime.combine(*x, tzinfo=NY).astimezone(timezone.utc) for x in (start, end))
    return a, b


def open_seconds(symbol: str, start: datetime, end: datetime) -> float:
    """Seconds between two times during which the market for ``symbol`` was open."""
    futures, total = symbol.endswith("=F"), 0.0
    day, last = start.astimezone(NY).date(), end.astimezone(NY).date() + timedelta(days=1)
    while day <= last:
        s = _session(day, futures)
        if s:
            total += max(0.0, (min(end, s[1]) - max(start, s[0])).total_seconds())
        day += timedelta(days=1)
    return total


# ---- helpers ----
def _bbl(x: Optional[float]) -> str:
    return "unknown" if x is None else f"{x / 1e6:,.1f}M barrels"


def _change(now: float, before: Optional[float], label: str) -> str:
    return f"{(now / before - 1) * 100:+.1f}% in about {label}" if before else f"change over {label} unknown"


def _age(seconds: float) -> str:
    return f"{seconds / DAY:.1f} days" if seconds >= 2 * DAY else f"{seconds / HOUR:.1f} h" if seconds >= HOUR else f"{seconds / 60:.0f} min"


class _Reader:
    """One briefing's view of the database. Each source method returns ``ts, now, limit, summary, data``."""

    def __init__(self, db: Database, symbol: str) -> None:
        self.db, self.symbol = db, symbol
        mode = settings.data_mode.lower()
        self.mode = mode if mode in ("live", "hybrid") else "simulation"   # same fallback as the scheduler
        self.now, self.real = utcnow(), realnow_capped()     # real-time sources never see past the (replay) clock
        self.sim_clock = self.mode == "simulation" or bool(clock_offset())
        # A clock behind real time is a replay: reads stop exactly at read_cap() (db.py does the same), without slack.
        self.cap: Optional[datetime] = read_cap() if clock_offset() < timedelta(0) else None
        self.simulated = self.sim_clock        # also set when any reading below turns out to be simulated
        # In live mode rows left behind by an earlier simulation are not data.
        self.src = " AND COALESCE(source,'') NOT LIKE 'simulator%'" if self.mode == "live" else ""

    async def rows(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        async with self.db.conn.execute(sql, args) as cur:
            return [dict(r) for r in await cur.fetchall()]

    def limit(self, key: str) -> float:
        if not self.sim_clock and key in LIMITS_S:
            return LIMITS_S[key]
        sim_s, real_s = SIM_LIMITS_S[key]
        try:
            speed = float(settings.get("connectors.simulator.speed_factor", 60.0) or 60.0)
        except (TypeError, ValueError):
            speed = 60.0
        return max(LIMITS_S.get(key, 0.0), sim_s, real_s * speed * 60)

    def upto(self, now: Optional[datetime] = None) -> str:
        """Upper bound of every read: the clock plus a little feed slack, never past the replay clock."""
        t = (now or self.now) + FUTURE_SLACK
        return _iso(t if self.cap is None or t <= self.cap else self.cap)

    # ---- ships ----
    async def positions(self) -> dict[str, Any]:
        (r,) = await self.rows(
            f"""SELECT COUNT(*) AS reports, COUNT(DISTINCT mmsi) AS ships, MAX(ts) AS ts,
                COUNT(DISTINCT CASE WHEN ts>=? THEN mmsi END) AS recent, COALESCE(SUM(source LIKE 'simulator%'),0) AS sim
                FROM positions WHERE ts>=? AND ts<=?{self.src}""",
            _iso(self.now - timedelta(seconds=self.limit("positions"))), _iso(self.now - SHIP_WINDOW), self.upto())
        if not r["ships"]:
            raise Missing("No ship has reported a position in the last 48 h.")
        self.simulated = self.simulated or r["sim"] > 0
        if 0 < r["recent"] < MIN_SHIPS:
            raise Missing(f"Only {r['recent']} ships reported recently; at least {MIN_SHIPS} are needed.")
        return {"ts": _dt(r["ts"]), "summary": f"{r['ships']:,} ships reported in the last 48 h, {r['recent']:,} of them "
                                               f"in the last {_age(self.limit('positions'))}.",
                "data": {"ships_48h": r["ships"], "ships_recent": r["recent"], "reports_48h": r["reports"],
                         "simulated_reports_48h": r["sim"]}}

    def partition(self, table: str) -> tuple[str, list[Any]]:
        """Replay partition predicate for ``signals`` / ``region_stats`` / ``cargo`` (``db.replay_filter``): the stored
        history plus, inside a replay, the rows that replay computed itself; never another replay's rows."""
        return replay_filter_for(self.db, "replay_id", table)

    async def cargo(self) -> dict[str, Any]:
        since, upto = _iso(self.now - SHIP_WINDOW), self.upto()
        part, pp = self.partition("cargo")
        rows = await self.rows(
            f"""SELECT ts, state, cargo_bbl, confidence FROM cargo WHERE id IN (
                  SELECT (SELECT id FROM cargo WHERE mmsi=s.mmsi AND ts>=? AND ts<=? AND {part} ORDER BY ts DESC, id DESC LIMIT 1)
                  FROM (SELECT DISTINCT mmsi FROM positions WHERE ts>=? AND ts<=?{self.src}) s)""", since, upto, *pp, since, upto)
        if not rows:
            raise Missing("No cargo estimate in the last 48 h.")
        n = {s: sum(r["state"] == s for r in rows) for s in ("laden", "partial", "ballast", "unknown")}
        bbl = sum(r["cargo_bbl"] or 0.0 for r in rows if r["state"] in ("laden", "partial"))
        conf = sum(r["confidence"] or 0.0 for r in rows) / len(rows)
        return {"ts": _dt(max(r["ts"] for r in rows)),
                "summary": f"{n['laden']:,} laden, {n['partial']:,} part laden and {n['ballast']:,} empty ships, {n['unknown']:,} "
                           f"unclear; about {_bbl(bbl)} on board. Average confidence {conf:.0%}.",
                "data": {"ships": len(rows), **n, "cargo_bbl": round(bbl), "avg_confidence": round(conf, 3)}}

    async def regions(self) -> dict[str, Any]:
        if self.mode == "live" and await self.rows("SELECT 1 FROM positions WHERE ts>=? AND ts<=? AND source LIKE 'simulator%' LIMIT 1",
                                                   _iso(self.now - SHIP_WINDOW), self.upto()):
            raise Missing("The fleet totals still include simulated ships from an earlier simulation. Use a fresh data folder "
                          "for live mode.")
        g = await self._global(self.now)
        if g is None or not g["vessels"]:
            raise Missing("No fleet totals have been computed yet.")
        ts = _dt(g["ts"])
        ago = {k: await self._global(ts - d, CHANGE_TOLERANCE) for k, d in (("24h", timedelta(days=1)), ("7d", timedelta(days=7)))}
        before = {k: r["laden_bbl"] if r else None for k, r in ago.items()}
        part, pp = self.partition("region_stats")
        table = await self.rows(f"SELECT * FROM region_stats WHERE ts=? AND region<>? AND {part} ORDER BY laden_bbl DESC",
                                g["ts"], GLOBAL_REGION, *pp)
        for row in table:
            row.pop("replay_id", None); row.pop("replay_key", None)
        speed = g["avg_laden_speed_kn"]
        return {"ts": ts, "summary":
                f"{_bbl(g['laden_bbl'])} at sea ({_change(g['laden_bbl'], before['24h'], '24 h')}, "
                f"{_change(g['laden_bbl'], before['7d'], '7 days')}); floating storage {_bbl(g['floating_storage_bbl'])}; "
                f"loading {_bbl(g['loadings_bbl_per_day'])} a day, discharging {_bbl(g['discharges_bbl_per_day'])} a day; laden ships "
                + (f"average {speed:.1f} knots." if speed is not None else "have no measured speed."),
                "data": {"global": g, "laden_bbl_24h_ago": before["24h"], "laden_bbl_7d_ago": before["7d"], "regions": table}}

    async def _global(self, at: datetime, within: timedelta = timedelta(days=3650)) -> Optional[dict[str, Any]]:
        upto = self.upto() if at == self.now else _iso(at)
        part, pp = self.partition("region_stats")
        r = await self.rows(f"SELECT * FROM region_stats WHERE region=? AND ts<=? AND ts>=? AND {part} ORDER BY ts DESC LIMIT 1",
                            GLOBAL_REGION, upto, _iso(at - within), *pp)
        if r:
            r[0].pop("replay_id", None); r[0].pop("replay_key", None)
        return r[0] if r else None

    async def aircraft(self) -> dict[str, Any]:
        (r,) = await self.rows(
            f"SELECT MAX(ts) AS ts, SUM(ts>=?) AS n, SUM(ts>=? AND on_ground=0) AS air FROM aircraft WHERE ts<=?{self.src}",
            *[_iso(self.now - timedelta(seconds=self.limit("aircraft")))] * 2, self.upto())
        if not r["ts"]:
            raise Missing("No aircraft have been seen.")
        return {"ts": _dt(r["ts"]), "summary": f"{r['n']:,} aircraft in view, {r['air']:,} in the air (a rough guide to jet fuel demand).",
                "data": {"aircraft": r["n"], "airborne": r["air"]}}

    async def weather(self) -> dict[str, Any]:
        raw = await self.db.get_kv("weather:latest")
        if not raw:
            raise Missing("The weather feed is off in simulation." if self.mode == "simulation" else "No weather has been read yet.")
        grid = json.loads(raw)
        points = [p for p in grid["points"] if p.get("wave_height_m") is not None]
        worst = max(points, key=lambda p: p["wave_height_m"], default=None)
        return {"ts": _dt(grid["ts"]), "data": {"points": grid["points"]},
                "summary": f"Highest waves {worst['wave_height_m']:.1f} m ({worst['name']}), from {len(points)} sea areas."
                if worst else "The last reading has no wave heights."}

    # ---- market ----
    async def _quote(self, symbol: str) -> dict[str, Any]:
        """Newest quote that is not dated in the future: the simulator's against its clock, others against real time."""
        found = []
        parts = [(self.now, "", True)] if self.mode == "simulation" else [(self.real, " AND COALESCE(source,'') NOT LIKE 'simulator%'", False)]
        if self.mode == "hybrid":
            parts.append((self.now, " AND source LIKE 'simulator%'", True))
        for now, where, sim in parts:
            for r in await self.rows(f"SELECT ts, close, source FROM prices WHERE symbol=? AND ts<=? AND close IS NOT NULL{where} "
                                     "ORDER BY ts DESC LIMIT 1", symbol, self.upto(now)):
                found.append({**r, "ts": _dt(r["ts"]), "now": now, "simulated": sim})
        if not found:
            raise Missing(f"No price for {symbol} is stored.")
        return min(found, key=lambda q: q["now"] - q["ts"])

    async def price(self, symbol: str) -> dict[str, Any]:
        q = await self._quote(symbol)
        ts, now = q["ts"], q["now"]
        data = {"symbol": symbol, "price": q["close"], "quote_ts": ts.isoformat(), "source": q["source"], "simulated": q["simulated"]}
        text = f"{symbol} last traded at {q['close']:,.2f}"
        if q["simulated"]:
            self.simulated = True
            return {"ts": ts, "now": now, "limit": self.limit("price"), "summary": text + " (simulated price).", "data": data}
        age, opened = max(0.0, (now - ts).total_seconds()), open_seconds(symbol, ts, now)
        is_open = open_seconds(symbol, now, now + timedelta(seconds=1)) > 0
        crossed = is_open and age - opened > 60   # a closure lies between the quote and now
        data |= {"market_open": is_open, "open_market_age_s": round(opened), "from_before_last_close": crossed}
        note = (", from before the market last closed." if crossed else "." if is_open else "; the market is closed now.")
        return {"ts": ts, "now": now, "limit": PRICE_OPEN_LIMIT_S + age - opened, "summary": text + note, "data": data}

    async def signal(self) -> dict[str, Any]:
        lookback = timedelta(days=float(settings.get("signals.lookback_days", 60) or 60))
        if self.mode == "live" and await self.rows("SELECT 1 FROM prices WHERE symbol='CL=F' AND ts>=? AND ts<=? AND source LIKE 'simulator%' LIMIT 1",
                                                   _iso(self.now - lookback), self.upto()):
            raise Missing("The score is built on simulated prices from an earlier simulation. Use a fresh data folder for live mode.")
        part, pp = self.partition("signals")
        r = await self.rows(f"SELECT * FROM signals WHERE name=? AND ts<=? AND {part} ORDER BY ts DESC LIMIT 1",
                            SIGNAL_NAME, self.upto(), *pp)
        if not r:
            raise Missing("The composite score has not been computed yet.")
        s = r[0]
        parts = {k: v for k, v in json.loads(s["components"] or "{}").items() if k in FEATURES}
        ok = [k for k, v in parts.items() if v.get("status") == "ok"]
        if not ok:
            raise Missing("There is not enough history yet to compute the composite score.")
        gaps = [FEATURE_LABELS[k] for k in FEATURES if k not in ok]
        drivers = "; ".join(f"{FEATURE_LABELS[k]} {parts[k]['contribution']:+.2f}" for k in FEATURES if k in ok)
        return {"ts": _dt(s["ts"]), "summary": f"Composite score {s['value']:+.2f}, strength {s['strength']:.0%}. Made up of: {drivers}."
                                               + (f" Not enough history for: {', '.join(gaps)}." if gaps else ""),
                "data": {k: s[k] for k in ("value", "direction", "strength", "explanation")} | {"components": parts, "gaps": gaps}}

    async def eia(self) -> dict[str, Any]:
        data, stale, text = {}, [], []
        for sym, label in (("US_CRUDE_STOCKS_KBBL", "US crude stocks"), ("WTI_SPOT", "WTI spot"), ("BRENT_SPOT", "Brent spot")):
            rows = await self.rows("SELECT ts, close, source FROM prices WHERE symbol=? AND ts<=? ORDER BY ts DESC LIMIT 2", sym, self.upto(self.real))
            if not rows:
                continue
            ts, v, prev = _dt(rows[0]["ts"]), rows[0]["close"], rows[1]["close"] if len(rows) > 1 else None
            data[sym] = {"value": v, "previous": prev, "period": ts.date().isoformat(), "source": rows[0]["source"]}
            stocks = sym == "US_CRUDE_STOCKS_KBBL"
            text.append(f"{label} {_bbl(v * 1000) if stocks else f'{v:,.2f}'} for {ts:%d %b %Y}"
                        + (f" ({(v - prev) / 1000:+.1f}M on the week before)" if stocks and prev is not None else ""))
            stale.append(((self.real - ts).total_seconds() / EIA_LIMITS_S[sym], ts, EIA_LIMITS_S[sym]))
        if not data:
            raise Missing("No official US oil data is stored. It needs a free EIA key.")
        _, ts, limit = max(stale)              # the most overdue series decides the status
        return {"ts": ts, "now": self.real, "limit": limit, "summary": "; ".join(text) + ".", "data": data}

    async def news(self) -> dict[str, Any]:
        if self.mode == "simulation":
            raise Missing("The news reader is off in simulation.")
        if not settings.get("connectors.news.enabled", True):
            raise Missing("The news reader is switched off in the settings.")
        checked = _dt(await self.db.get_kv("news:checked"))
        if checked is None:
            raise Missing("The news has not been checked yet.")
        if self.cap is not None and checked > self.real:
            checked = self.real        # the connector's wall-clock stamp, shown as of the replay clock (the reader is paused)
        # Stories up to the capped clock only: upto(self.real) is <= read_cap() during a replay, so nothing later leaks.
        rows = await self.rows("SELECT ts, title, source, url, topics, lean FROM news WHERE ts>=? AND ts<=? ORDER BY ts DESC",
                               _iso(self.real - timedelta(hours=NEWS_HOURS)), self.upto(self.real))
        topics: dict[str, int] = {}
        for r in rows:
            r["topics"] = [t for t in (r["topics"] or "").split(",") if t]
            for t in r["topics"]:
                topics[t] = topics.get(t, 0) + 1
        topics = dict(sorted(topics.items(), key=lambda kv: -kv[1]))
        lean = {"up": sum(r["lean"] > 0 for r in rows), "down": sum(r["lean"] < 0 for r in rows), "unclear": sum(r["lean"] == 0 for r in rows)}
        poll = max(300.0, float(settings.get("connectors.news.poll_seconds", 900) or 900))
        return {"ts": checked, "now": self.real, "limit": 2 * poll + 60,       # same rule as /api/news
                "summary": f"{len(rows)} oil stories in {NEWS_HOURS} h: by keyword, {lean['up']} point to higher prices, {lean['down']} to lower, "
                           f"{lean['unclear']} unclear." + (f" Main topics: {', '.join(list(topics)[:3])}." if topics else ""),
                "data": {"stories": len(rows), "lean": lean, "topics": topics, "headlines": rows[:5]}}

    # ---- one source, never raising ----
    async def read(self, name: str, label: str, group: str, required: bool, fn: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        out: dict[str, Any] = {"name": name, "label": label, "group": group, "required": required, "status": "missing",
                               "age_s": None, "limit_s": None, "summary": "", "data": None}
        try:
            r = await fn()
            age = ((r.get("now") or self.now) - r["ts"]).total_seconds()
            limit = r["limit"] if "limit" in r else self.limit(name)
            if age < -FUTURE_SLACK.total_seconds():
                raise Missing("The newest reading is dated in the future, so it cannot be trusted.")
            age = max(0.0, age)
            out |= {"status": "ok" if age <= limit else "stale", "age_s": round(age, 1), "limit_s": round(limit, 1),
                    "summary": r["summary"], "data": r["data"]}
            if age > limit:
                out["summary"] = f"Out of date: {_age(age)} old, the limit is {_age(limit)}. {r['summary']}"
        except Missing as e:
            out["summary"] = str(e)
        except Exception as e:  # noqa: BLE001 - one broken source must not hide the others
            log.warning("briefing source %s failed: %s: %s", name, type(e).__name__, e)
            out["summary"] = f"Could not be read ({type(e).__name__})."
        return out


def _short(symbol: str, simulated: bool, ts: datetime, sources: list[dict[str, Any]], blocked: list[str]) -> str:
    """At most 300 characters, for an order note. Leaves out what is missing or stale rather than guessing."""
    ok = {s["name"]: s["data"] for s in sources if s["status"] == "ok"}
    bits = [f"Briefing {ts:%Y-%m-%d %H:%M} UTC{' (simulated)' if simulated else ''}: {len(ok)} of {len(sources)} sources ok"]
    if blocked:
        bits.append("NOT READY: " + ", ".join(blocked))
    bits += [f"{lbl} {ok[k]['price']:,.2f}" for k, lbl in (("instrument_price", symbol), ("wti_price", "WTI"), ("brent_price", "Brent"))
             if k in ok and not (k == "wti_price" and symbol == "CL=F") and not (k == "brent_price" and symbol == "BZ=F")]
    if "signal" in ok:
        bits.append(f"score {ok['signal']['value']:+.2f}")
    if "regions" in ok:
        g = ok["regions"]["global"]
        bits.append(f"at sea {_bbl(g['laden_bbl'])} ({_change(g['laden_bbl'], ok['regions']['laden_bbl_24h_ago'], '24 h')})")
        bits.append(f"floating {_bbl(g['floating_storage_bbl'])}")
    if "news" in ok:
        bits.append("news {up} up, {down} down, {unclear} unclear".format(**ok["news"]["lean"]))
    text = "; ".join(bits)
    return text if len(text) <= 300 else text[:297] + "..."


async def build(db: Database, symbol: str = "USO") -> dict[str, Any]:
    """Read every source for a trade in ``symbol``. Read-only; a source that fails is reported as missing."""
    t0, symbol = time.perf_counter(), symbol.strip().upper()
    c = _Reader(db, symbol)
    sources = [await c.read(*spec) for spec in (
        ("positions", "Ship positions", "ships", True, c.positions),
        ("cargo", "Cargo on board", "ships", True, c.cargo),
        ("regions", "Fleet totals by region", "ships", True, c.regions),
        ("aircraft", "Aircraft", "ships", False, c.aircraft),
        ("weather", "Weather at sea", "ships", False, c.weather),
        ("instrument_price", f"{symbol} price", "market", True, lambda: c.price(symbol)),
        ("wti_price", "WTI price", "market", True, lambda: c.price("CL=F")),
        ("brent_price", "Brent price", "market", False, lambda: c.price("BZ=F")),
        ("signal", "Composite score", "market", True, c.signal),
        ("eia", "Official US oil data", "market", False, c.eia),
        ("news", "Oil news", "market", c.mode != "simulation", c.news),
    )]
    bad = [s for s in sources if s["required"] and s["status"] != "ok"]
    return {"ts": c.now.isoformat(), "symbol": symbol, "ready": not bad, "blockers": [f"{s['label']}: {s['summary']}" for s in bad],
            "simulated": c.simulated, "sources": sources, "took_ms": round((time.perf_counter() - t0) * 1000, 1),
            "summary": _short(symbol, c.simulated, c.now, sources, [s["label"] for s in bad])}


__all__ = ["build", "open_seconds", "LIMITS_S", "SIM_LIMITS_S", "PRICE_OPEN_LIMIT_S", "EIA_LIMITS_S"]
