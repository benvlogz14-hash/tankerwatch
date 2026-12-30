"""Ship pulse: once an hour, what loaded tankers do at the world's oil chokepoints, and pretend trades on sudden changes.

Live mode only. Nothing here places an order, and it never touches the bot, its signal or any account.
The founders asked for quick trades in both directions (30 December 2026). Betting on a fall exists ONLY in this pretend record:
rule R1 (never short, never borrow) stands unchanged for every account in the app.

Everything is fixed before the first real ship was seen. Changing a number means a new VERSION and a new, empty record:
  quiet   loaded ships through a strait in 24 hours fall below half their usual number     -> oil should rise
  waiting twice the usual number of loaded ships lie still there                            -> oil should rise
  rush    twice the usual number of loaded ships come through                               -> oil should fall
"Usual" is the middle value of the last 14 days, and needs 7 days of hourly readings first, a whole week, because weekends differ.
Ships are counted over a whole day, because the canal runs in convoys: over 6 hours the time of day alone looked like 20 events a month.
The price of that: when a strait closes at once, this notices about half a day later, which is late for a quick bet. A faster version
would have to compare with the same hour of other days, and first pass the random-traffic test in ``tests/test_pulse.py``.
A reading only counts while the feed heard at least half its usual number of ships of ANY kind in each of the 24 hours before it
(``ingest/heard.py``). A restart of a few minutes does no harm, but a computer that slept or a silent receiver is never read as an empty strait.
A trade starts at the first USO price AFTER the event was written down and ends 72 hours later. Cost 0.15 % each way.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Iterable, NamedTuple, Optional

log = logging.getLogger("tankerwatch.pulse")
HEARD_TABLE = "CREATE TABLE IF NOT EXISTS ships_heard (hour TEXT, place TEXT, ships INTEGER, PRIMARY KEY(hour, place));"   # filled by ingest/heard.py

VERSION = 2
#: Passages are counted over PASS_H hours, everything else over the last NOW_H.
PASS_H, NOW_H, USUAL_DAYS, NEED_READINGS, HOLD_H = 24, 6, 14, 168, 72
STILL_KN, COST = 1.0, 0.0015
#: Smallest usual number an event is believed at. Higher for ships lying still, because they come in groups and stay together
#: (measured by Jeffrey, ``results/arena/exam/fresh/pulse_still_check.txt``).
MIN_USUAL = {"passed": 8, "still": 20}
#: Small numbers halve and double by pure chance: 10 ships a day become 4 or 21 about three times a month with nothing going on.
#: A change must also be this many times the usual swing, which is the square root of the usual number.
CHANCE = 3.5


class Place(NamedTuple):
    box: tuple[float, float, float, float]       # south, north, west, east
    axis: str                                    # the line to cross: "lon" or "lat" ...
    line: float                                  # ... and where it runs
    south_end: float = -90.0                     # the line only counts north of this


#: Drawn from the map, not yet checked against real tracks.
PLACES: dict[str, Place] = {
    "Hormuz": Place((24.8, 27.2, 55.0, 57.6), "lon", 56.4, 25.8),     # further south the same longitude runs through the Fujairah anchorage
    "Bab el-Mandeb": Place((11.8, 13.8, 42.6, 44.2), "lat", 12.6),
    "Suez": Place((29.3, 31.6, 32.0, 32.9), "lat", 30.7),             # in the canal itself, north of the lakes where ships wait
    "Singapore": Place((0.9, 1.7, 103.0, 104.7), "lon", 103.8),
}
EVENTS = {"quiet": "rise", "waiting": "rise", "rush": "fall"}
TABLES = """
CREATE TABLE IF NOT EXISTS pulse_readings (version INTEGER, ts TEXT, place TEXT, heard INTEGER, loaded INTEGER, still INTEGER,
  passed INTEGER, bbl REAL, bbl_miles_per_hour REAL, whole INTEGER, PRIMARY KEY(version, ts, place));
CREATE TABLE IF NOT EXISTS pulse_trades (version INTEGER, ts TEXT, place TEXT, event TEXT, bet TEXT, value REAL, usual REAL,
  entry_ts TEXT, entry REAL, exit_ts TEXT, exit REAL, PRIMARY KEY(version, ts, place, event));
"""


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat()


def reading(place: str, rows: Iterable[tuple[int, float, float, float]], barrels: dict[int, float]) -> dict[str, Any]:
    """One reading. ``rows``: (ship, lat, lon, knots), oldest first. ``barrels``: ships known to be loaded."""
    p = PLACES[place]
    first: dict[int, bool] = {}
    last: dict[int, bool] = {}
    speed: dict[int, float] = {}
    for ship, lat, lon, knots in rows:
        speed[ship] = knots or 0.0
        if lat > p.south_end:
            last[ship] = (lon if p.axis == "lon" else lat) > p.line
            first.setdefault(ship, last[ship])
    loaded = {s: k for s, k in speed.items() if s in barrels}
    return {"heard": len(speed), "loaded": len(loaded), "still": sum(k < STILL_KN for k in loaded.values()),
            "passed": sum(first[s] != last[s] for s in loaded if s in last),
            "bbl": sum(barrels[s] for s in loaded), "bbl_miles_per_hour": sum(barrels[s] * k for s, k in loaded.items())}


def events(now: dict[str, Any], past: list[dict[str, Any]]) -> list[tuple[str, float, float]]:
    """(event, value, usual) for each sudden change. ``now`` and ``past`` are whole readings only (see :func:`unbroken`)."""
    if len(past) < NEED_READINGS:
        return []
    usual = {k: median(p[k] for p in past) for k in ("heard", "still", "passed")}
    if now["heard"] < usual["heard"] / 2:
        return []
    out = []
    for event, kind, up in (("quiet", "passed", False), ("rush", "passed", True), ("waiting", "still", True)):
        n, u = now[kind], usual[kind]
        sudden = n > u * 2 if up else n < u / 2
        if u >= MIN_USUAL[kind] and sudden and abs(n - u) >= CHANCE * u ** 0.5:
            out.append((event, n, u))
    return out


def gain(bet: str, entry: float, exit_: float) -> float:
    """Share won or lost after cost. A pretend bet can lose at most its whole stake."""
    move = exit_ / entry - 1
    return max(-1.0, (move if bet == "rise" else -move) - 2 * COST)


async def _rows(db: Any, sql: str, args: tuple = ()) -> list[Any]:
    cur = await db.conn.execute(sql, args)
    return list(await cur.fetchall())


async def unbroken(db: Any, place: str, now: datetime) -> bool:
    """True when the feed heard at least half its usual number of ships, of any kind, in each of the last 24 full hours."""
    end = now.replace(minute=0, second=0, microsecond=0)
    heard = {r[0]: r[1] for r in await _rows(db, "SELECT hour, ships FROM ships_heard WHERE place=? AND hour>=? AND hour<?",
                                             (place, _iso(end - timedelta(days=USUAL_DAYS)), _iso(end)))}
    if not heard:
        return False
    enough = median(heard.values()) / 2
    return all(heard.get(_iso(end - timedelta(hours=h)), 0) >= max(enough, 1) for h in range(1, PASS_H + 1))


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
    await db.conn.executescript(TABLES + HEARD_TABLE)
    ts, found = _iso(now), 0
    hour = _iso(now.replace(minute=0, second=0))
    if await _rows(db, "SELECT 1 FROM pulse_readings WHERE version=? AND ts>=? LIMIT 1", (VERSION, hour)):
        return 0                                     # this hour is already written, for example after a restart
    for place, p in PLACES.items():
        south, north, west, east = p.box
        rows = [tuple(r) for r in await _rows(db, "SELECT mmsi, lat, lon, sog_kn, ts FROM positions WHERE ts>? AND ts<=? AND lat BETWEEN ? AND ? "
                                              "AND lon BETWEEN ? AND ? AND source!='simulator' ORDER BY ts", (_iso(now - timedelta(hours=PASS_H)), ts, south, north, west, east))]
        barrels, recent = await _loaded(db, {r[0] for r in rows}), _iso(now - timedelta(hours=NOW_H))
        new = reading(place, [r[:4] for r in rows if r[4] > recent], barrels)
        new["passed"] = reading(place, [r[:4] for r in rows], barrels)["passed"]
        whole = await unbroken(db, place, now)
        past = [dict(r) for r in await _rows(db, "SELECT heard, still, passed FROM pulse_readings WHERE version=? AND place=? AND whole=1 AND ts>=? AND ts<?",
                                             (VERSION, place, _iso(now - timedelta(days=USUAL_DAYS)), ts))]
        for event, value, usual in events(new, past) if whole else ():
            if await _rows(db, "SELECT 1 FROM pulse_trades WHERE version=? AND place=? AND event=? AND ts>?", (VERSION, place, event, _iso(now - timedelta(hours=HOLD_H)))):
                continue                             # the same event is still running
            await db.conn.execute("INSERT INTO pulse_trades (version,ts,place,event,bet,value,usual) VALUES (?,?,?,?,?,?,?)",
                                  (VERSION, ts, place, event, EVENTS[event], value, usual))
            found += 1
        await db.conn.execute("INSERT INTO pulse_readings VALUES (?,?,?,?,?,?,?,?,?,?)",
                              (VERSION, ts, place, *(new[k] for k in ("heard", "loaded", "still", "passed", "bbl", "bbl_miles_per_hour")), int(whole)))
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
    places = [dict(r) for r in await _rows(db, "SELECT p.* FROM pulse_readings p JOIN (SELECT place, MAX(ts) t FROM pulse_readings WHERE version=? GROUP BY place) m "
                                           "ON p.place=m.place AND p.ts=m.t WHERE p.version=?", (VERSION, VERSION))]
    n = max([r[0] for r in await _rows(db, "SELECT SUM(whole) FROM pulse_readings WHERE version=? GROUP BY place", (VERSION,))], default=0) or 0
    trades = [dict(r) for r in await _rows(db, "SELECT * FROM pulse_trades WHERE version=? ORDER BY ts DESC", (VERSION,))]
    for t in trades:
        t["gain"] = gain(t["bet"], t["entry"], t["exit"]) if t["exit"] else None
    done = [t["gain"] for t in trades if t["gain"] is not None]
    return {"stage": "waiting" if not places else "learning" if n < NEED_READINGS else "running", "readings": n, "need": NEED_READINGS, "places": places,
            "trades": trades[:50], "finished": len(done), "won": sum(g > 0 for g in done), "average": sum(done) / len(done) if done else None}
