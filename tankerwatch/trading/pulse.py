"""Ship pulse: once an hour, what loaded tankers do at the world's oil chokepoints, and pretend trades on sudden changes.

Live mode only. Nothing here places an order, and it never touches the bot, its signal or any account.
The founders asked for quick trades in both directions (30 December 2026). Betting on a fall exists ONLY in this pretend record:
rule R1 (never short, never borrow) stands unchanged for every account in the app.

Everything is fixed before the first real ship was seen. Changing a number means a new VERSION and a new, empty record:
  quiet   loaded ships through a strait in 6 hours fall below half their usual number      -> oil should rise
  waiting twice the usual number of loaded ships lie still there                            -> oil should rise
  rush    twice the usual number of loaded ships come through                               -> oil should fall
"Usual" is the middle value of the last 14 days, and needs 7 days of hourly readings first, a whole week, because weekends differ.
A trade starts at the first USO price AFTER the event was written down and ends 72 hours later. Cost 0.15 % each way.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Iterable, Optional

log = logging.getLogger("tankerwatch.pulse")

VERSION = 1
WINDOW_H, USUAL_DAYS, NEED_READINGS, HOLD_H = 6, 14, 168, 72
STILL_KN, MIN_USUAL, COST = 1.0, 4, 0.0015
#: name -> (south, north, west, east), then the line to cross: ("lon" or "lat", value)
PLACES: dict[str, tuple[tuple[float, float, float, float], tuple[str, float]]] = {
    "Hormuz": ((24.8, 27.2, 55.0, 57.6), ("lon", 56.4)),
    "Bab el-Mandeb": ((11.8, 13.8, 42.6, 44.2), ("lat", 12.6)),
    "Suez": ((29.3, 31.6, 32.0, 32.9), ("lat", 30.4)),
    "Singapore": ((0.9, 1.7, 103.0, 104.7), ("lon", 103.8)),
}
EVENTS = {"quiet": "rise", "waiting": "rise", "rush": "fall"}
TABLES = """
CREATE TABLE IF NOT EXISTS ship_pulse (version INTEGER, ts TEXT, place TEXT, heard INTEGER, loaded INTEGER, still INTEGER,
  passed INTEGER, bbl REAL, bbl_miles_per_hour REAL, PRIMARY KEY(version, ts, place));
CREATE TABLE IF NOT EXISTS pulse_trades (version INTEGER, ts TEXT, place TEXT, event TEXT, bet TEXT, value REAL, usual REAL,
  entry_ts TEXT, entry REAL, exit_ts TEXT, exit REAL, PRIMARY KEY(version, ts, place, event));
"""


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat()


def reading(place: str, rows: Iterable[tuple[int, float, float, float]], barrels: dict[int, float]) -> dict[str, Any]:
    """One reading. ``rows``: (ship, lat, lon, knots), oldest first. ``barrels``: ships known to be loaded."""
    axis, line = PLACES[place][1]
    first: dict[int, bool] = {}
    last: dict[int, tuple[bool, float]] = {}
    for ship, lat, lon, knots in rows:
        side = (lon if axis == "lon" else lat) > line
        first.setdefault(ship, side)
        last[ship] = (side, knots or 0.0)
    loaded = {s: v for s, v in last.items() if s in barrels}
    return {"heard": len(last), "loaded": len(loaded), "still": sum(k < STILL_KN for _, k in loaded.values()),
            "passed": sum(first[s] != side for s, (side, _) in loaded.items()),
            "bbl": sum(barrels[s] for s in loaded), "bbl_miles_per_hour": sum(barrels[s] * k for s, (_, k) in loaded.items())}


def events(now: dict[str, Any], past: list[dict[str, Any]]) -> list[tuple[str, float, float]]:
    """(event, value, usual) for each sudden change. A receiver that went silent is not an event."""
    if len(past) < NEED_READINGS:
        return []
    usual = {k: median(p[k] for p in past) for k in ("heard", "still", "passed")}
    if now["heard"] < usual["heard"] / 2:
        return []
    out = []
    if usual["passed"] >= MIN_USUAL and now["passed"] < usual["passed"] / 2:
        out.append(("quiet", now["passed"], usual["passed"]))
    if usual["passed"] >= MIN_USUAL and now["passed"] > usual["passed"] * 2:
        out.append(("rush", now["passed"], usual["passed"]))
    if usual["still"] >= MIN_USUAL and now["still"] > usual["still"] * 2:
        out.append(("waiting", now["still"], usual["still"]))
    return out


def gain(bet: str, entry: float, exit_: float) -> float:
    """Share won or lost after cost. A pretend bet can lose at most its whole stake."""
    move = exit_ / entry - 1
    return max(-1.0, (move if bet == "rise" else -move) - 2 * COST)


async def _rows(db: Any, sql: str, args: tuple = ()) -> list[Any]:
    cur = await db.conn.execute(sql, args)
    return list(await cur.fetchall())


async def _price_after(db: Any, ts: str) -> Optional[tuple[str, float]]:
    """The first real five-minute USO price at or after ``ts``."""
    r = await _rows(db, "SELECT ts, close FROM prices WHERE symbol='USO' AND source LIKE '%:5m' AND ts>=? AND close>0 ORDER BY ts LIMIT 1", (ts,))
    return (r[0][0], float(r[0][1])) if r else None


async def _loaded(db: Any, ships: set[int]) -> dict[int, float]:
    out: dict[int, float] = {}
    for ship in ships:
        r = await _rows(db, "SELECT cargo_bbl, state FROM cargo WHERE mmsi=? AND replay_id IS NULL ORDER BY ts DESC LIMIT 1", (ship,))
        if r and r[0][1] == "laden" and r[0][0]:
            out[ship] = float(r[0][0])
    return out


async def step(db: Any, now: Optional[datetime] = None) -> int:
    """Write this hour down, open and close pretend trades. Returns the number of new events. A written line never changes."""
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    await db.conn.executescript(TABLES)
    ts, found = _iso(now), 0
    hour = _iso(now.replace(minute=0, second=0))
    if await _rows(db, "SELECT 1 FROM ship_pulse WHERE version=? AND ts>=? LIMIT 1", (VERSION, hour)):
        return 0                                     # this hour is already written, for example after a restart
    for place, ((south, north, west, east), _) in PLACES.items():
        rows = [tuple(r) for r in await _rows(db, "SELECT mmsi, lat, lon, sog_kn FROM positions WHERE ts>? AND ts<=? AND lat BETWEEN ? AND ? "
                                              "AND lon BETWEEN ? AND ? AND source!='simulator' ORDER BY ts", (_iso(now - timedelta(hours=WINDOW_H)), ts, south, north, west, east))]
        new = reading(place, rows, await _loaded(db, {r[0] for r in rows}))
        past = [dict(r) for r in await _rows(db, "SELECT heard, still, passed FROM ship_pulse WHERE version=? AND place=? AND ts>=? AND ts<?",
                                             (VERSION, place, _iso(now - timedelta(days=USUAL_DAYS)), ts))]
        for event, value, usual in events(new, past):
            if await _rows(db, "SELECT 1 FROM pulse_trades WHERE version=? AND place=? AND event=? AND ts>?", (VERSION, place, event, _iso(now - timedelta(hours=HOLD_H)))):
                continue                             # the same event is still running
            await db.conn.execute("INSERT INTO pulse_trades (version,ts,place,event,bet,value,usual) VALUES (?,?,?,?,?,?,?)",
                                  (VERSION, ts, place, event, EVENTS[event], value, usual))
            found += 1
        await db.conn.execute("INSERT INTO ship_pulse VALUES (?,?,?,?,?,?,?,?,?)", (VERSION, ts, place, *(new[k] for k in ("heard", "loaded", "still", "passed", "bbl", "bbl_miles_per_hour"))))
    for t in await _rows(db, "SELECT ts, place, event, entry_ts FROM pulse_trades WHERE version=? AND exit IS NULL", (VERSION,)):
        key = (VERSION, t[0], t[1], t[2])
        entry_ts = t[3]
        if entry_ts is None and (p := await _price_after(db, t[0])):
            entry_ts = p[0]
            await db.conn.execute("UPDATE pulse_trades SET entry_ts=?, entry=? WHERE version=? AND ts=? AND place=? AND event=?", (*p, *key))
        if entry_ts and (p := await _price_after(db, _iso(datetime.fromisoformat(entry_ts) + timedelta(hours=HOLD_H)))):
            await db.conn.execute("UPDATE pulse_trades SET exit_ts=?, exit=? WHERE version=? AND ts=? AND place=? AND event=?", (*p, *key))
    await db.conn.commit()
    return found


async def status(db: Any, live: bool) -> dict[str, Any]:
    if not live:
        return {"stage": "off", "places": [], "trades": []}
    await db.conn.executescript(TABLES)
    places = [dict(r) for r in await _rows(db, "SELECT p.* FROM ship_pulse p JOIN (SELECT place, MAX(ts) t FROM ship_pulse WHERE version=? GROUP BY place) m "
                                           "ON p.place=m.place AND p.ts=m.t WHERE p.version=?", (VERSION, VERSION))]
    n = (await _rows(db, "SELECT COUNT(DISTINCT ts) FROM ship_pulse WHERE version=?", (VERSION,)))[0][0]
    trades = [dict(r) for r in await _rows(db, "SELECT * FROM pulse_trades WHERE version=? ORDER BY ts DESC", (VERSION,))]
    for t in trades:
        t["gain"] = gain(t["bet"], t["entry"], t["exit"]) if t["exit"] else None
    done = [t["gain"] for t in trades if t["gain"] is not None]
    return {"stage": "waiting" if not n else "learning" if n < NEED_READINGS else "running", "readings": n, "need": NEED_READINGS, "places": places,
            "trades": trades[:50], "finished": len(done), "won": sum(g > 0 for g in done), "average": sum(done) / len(done) if done else None}
