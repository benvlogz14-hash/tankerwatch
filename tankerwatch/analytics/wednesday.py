"""The Wednesday number: can our ships tell the official oil number before the government does?

Every Wednesday the EIA (the US energy office) publishes last week's crude oil trade. From Monday noon (UTC) on this module writes down a guess of
*imports by sea minus exports* made from the tankers that unloaded and loaded at US berths, and later puts the real number next to it.
No price, no bet, no account, and nothing here reaches the trading signal.

Everything is fixed before the first real ship was seen. Changing a number means a new VERSION and a new, empty record:
  ships    ``berths.py``, the rules that passed the exam on 2023 to 2025 (``results/ships/LOCK2.md``)
  J3       average of the last 13 official numbers + half of the ships' swing around their own 13-week average
  blend    the past official numbers and the ships together, fitted once on 2021 to 2025 (``results/ships/LOCK3.md``). This is the one we judge
  plain    the same without the ships
  rivals   the average of 13 weeks, last week, the same week last year, the average of 4 weeks
  verdict  after 52 counted weeks: the blend misses less than plain and all four rivals, AND less than 95 % of 5,000 copies with the ship part dealt to other weeks
Every week gets one line, and a written line never changes. It carries when it was saved and when the official number was due (Wednesday, 10:30 in New York;
after a holiday the number comes later, which only makes this stricter). It is written down as *not counted*, without a guess, if it was saved too late, if the feed was silent
for too long, or if our count of the gas ships was off (``gas_count.py``). Old weeks are never filled in afterwards.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta, timezone
from statistics import mean
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..trading.pulse import HEARD_TABLE
from . import berths, gas_count

log = logging.getLogger("tankerwatch.wednesday")

VERSION = 3                      # 3: berths, exports and the blend. 2 counted arrivals and guessed imports; it never had a real week
URL = "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s={}&f=W"
SERIES = {"imports": "WCRIMUS2", "from_canada": "W_EPC0_IM0_NUS-NCA_MBBLD", "exports": "WCREXUS2"}
NY = ZoneInfo("America/New_York")
BACK, NEED_BEFORE, SHARE, NEED_WEEKS, COPIES, MIN_HOURS, RUN_UP = 13, 4, 0.5, 52, 5000, 6, 5
BLEND = {"one": -11.1764, "last": -0.0866, "four": 0.3497, "ship": 1.6555}
PLAIN = {"one": -29.7205, "last": -0.0188, "four": 0.3457}
RIVALS = ("average13", "last_week", "last_year", "average4")
#: name -> (south, north, west, east). Where the feed must be heard. Drawn from the map.
AREAS: dict[str, tuple[float, float, float, float]] = {
    "US Gulf coast": (25.5, 31.0, -98.0, -88.0),
    "Delaware and New York": (38.4, 40.9, -75.8, -73.5),
    "Los Angeles": (33.3, 34.1, -118.9, -117.9),
    "San Francisco": (37.3, 38.3, -123.0, -121.9),
    "Puget Sound": (48.3, 49.0, -122.85, -122.3),             # stays east of the way out of Vancouver
}
TABLES = """
CREATE TABLE IF NOT EXISTS wednesday_ships (version INTEGER, week TEXT, sea REAL, exports REAL, cargoes INTEGER, whole INTEGER, PRIMARY KEY(version, week));
CREATE TABLE IF NOT EXISTS wednesday_lines (version INTEGER, week TEXT, saved TEXT, due TEXT, late INTEGER, counted INTEGER, why TEXT, ship REAL, blend REAL, plain REAL, j3 REAL,
  average13 REAL, last_week REAL, last_year REAL, average4 REAL, actual REAL, seen TEXT, PRIMARY KEY(version, week));
"""


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat()


def parse(page: str) -> dict[date, float]:
    """The EIA's history page -> {Friday the week ended: thousand barrels a day}."""
    out: dict[date, float] = {}
    for year, row in re.findall(r"(\d{4})-[A-Z][a-z]{2}\s*</td>(.*?)</tr>", page, re.S):
        for month, day, value in re.findall(r"(\d\d)/(\d\d)&nbsp;\s*</td>\s*<td[^>]*>\s*([\d,]+)&nbsp;", row):
            out[date(int(year), int(month), int(day))] = float(value.replace(",", ""))
    return out


async def fetch() -> dict[date, float]:
    """Imports by sea (all imports without Canada's) minus exports, week by week."""
    import httpx
    got = {}
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        for name, series in SERIES.items():
            r = await client.get(URL.format(series))
            r.raise_for_status()
            got[name] = parse(r.text)
            if len(got[name]) < 60:
                raise ValueError(f"the EIA page of {name} looks different, no numbers found")
    return {w: got["imports"][w] - got["from_canada"][w] - got["exports"][w] for w in got["imports"].keys() & got["from_canada"].keys() & got["exports"].keys()}


def window(week: date) -> tuple[datetime, datetime]:
    """The EIA week that ends on this Friday, 7 in the morning in New York."""
    return tuple(datetime.combine(week - timedelta(days=d), time(7), NY).astimezone(timezone.utc) for d in (7, 0))  # type: ignore[return-value]


def ready(week: date) -> datetime:
    """Monday noon: ships that left on Friday have been heard at sea."""
    return datetime.combine(week + timedelta(days=3), time(12), timezone.utc)


def due(week: date) -> datetime:
    return datetime.combine(week + timedelta(days=5), time(10, 30), NY).astimezone(timezone.utc)


def guesses(week: date, ships: dict[date, float], numbers: dict[date, float]) -> Optional[dict[str, float]]:
    """``ships``: unloaded minus loaded by week, sound weeks only. None if an official number of the past is missing."""
    before = [week - timedelta(days=7 * i) for i in range(1, BACK + 1)]
    past, year_ago = [numbers[w] for w in before if w in numbers], numbers.get(week - timedelta(days=364))
    if len(past) < BACK or year_ago is None:
        return None
    a13, a4 = mean(past), mean(past[:4])
    ship = SHARE * (ships[week] - mean(ships[w] for w in before if w in ships))
    base = {k: a13 + c["one"] + c["last"] * (past[0] - a13) + c["four"] * (a4 - a13) for k, c in (("blend", BLEND), ("plain", PLAIN))}
    return {"ship": ship, "blend": base["blend"] + BLEND["ship"] * ship, "plain": base["plain"], "j3": a13 + ship,
            "average13": a13, "last_week": past[0], "last_year": year_ago, "average4": a4}


def verdict(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Average miss of every guess over the first 52 counted weeks, and the share of dealt-out copies the blend beats."""
    rows = sorted((r for r in rows if r["counted"] and r["actual"] is not None), key=lambda r: r["week"])[:NEED_WEEKS]
    if not rows:
        return {"finished": 0, "miss": {}, "beats_copies": None, "passed": None}
    miss = {k: mean(abs(r[k] - r["actual"]) for r in rows) for k in ("blend", "j3", "plain", *RIVALS)}
    if len(rows) < NEED_WEEKS:
        return {"finished": len(rows), "miss": miss, "beats_copies": None, "passed": None}
    part, rng, worse = [BLEND["ship"] * r["ship"] for r in rows], random.Random(1), 0
    rest = [r["blend"] - s - r["actual"] for r, s in zip(rows, part)]
    for _ in range(COPIES):
        rng.shuffle(part)
        worse += mean(abs(a + s) for a, s in zip(rest, part)) > miss["blend"]
    best = all(miss["blend"] < miss[k] for k in ("plain", *RIVALS))
    return {"finished": len(rows), "miss": miss, "beats_copies": worse / COPIES, "passed": best and worse / COPIES >= 0.95}


async def _rows(db: Any, sql: str, args: tuple = ()) -> list[Any]:
    return list(await (await db.conn.execute(sql, args)).fetchall())


async def _heard_all_days(db: Any, start: datetime, end: datetime) -> bool:
    """At least 6 heard hours in every 24 hours in a row: the computer may sleep at night, but not for a whole day."""
    marks = ",".join("?" * len(AREAS))
    hours = {r[0] for r in await _rows(db, f"SELECT DISTINCT hour FROM ships_heard WHERE place IN ({marks}) AND ships>0 AND hour>=? AND hour<?",
                                       (*AREAS, _iso(start), _iso(end)))}
    heard = [_iso(start + timedelta(hours=h)) in hours for h in range(int((end - start).total_seconds() // 3600))]
    return all(sum(heard[i:i + 24]) >= MIN_HOURS for i in range(len(heard) - 23))


async def _count(db: Any, week: date) -> None:
    """Write down what was unloaded and loaded in one week, from what was heard until Monday noon."""
    start, end = window(week)
    a, b = _iso(start - timedelta(days=18)), _iso(ready(week))
    sizes = {r[0]: (float(r[1]), float(r[2])) for r in await _rows(
        db, "SELECT mmsi, length_m, beam_m FROM vessels WHERE mmsi IN (SELECT DISTINCT mmsi FROM positions WHERE ts>? AND ts<=? AND sog_kn<0.7 "
            "AND lat BETWEEN 17 AND 50 AND lon BETWEEN -162 AND -60 AND source!='simulator')", (a, b)) if berths.crude_size(r[1], r[2])}
    rows: list[tuple] = []
    for ship in sizes:
        rows += [tuple(r) for r in await _rows(db, "SELECT mmsi, ts, lat, lon, sog_kn, nav_status, draught_m FROM positions WHERE mmsi=? AND ts>? AND ts<=? "
                                                   "AND source!='simulator' ORDER BY ts", (ship, a, b))]
    found = await asyncio.to_thread(lambda: berths.weekly(berths.stops(berths.hourly(rows), sizes)))
    sea, exports, cargoes = found.get(week, (0.0, 0.0, 0))
    whole = cargoes > 0 and await _heard_all_days(db, start - timedelta(days=RUN_UP), end)
    await db.conn.execute("INSERT INTO wednesday_ships VALUES (?,?,?,?,?,?)", (VERSION, week.isoformat(), sea, exports, cargoes, int(whole)))


async def step(db: Any, now: Optional[datetime] = None, get: Callable[[], Awaitable[dict[date, float]]] = fetch, ears: Callable[..., Awaitable[Any]] = gas_count.check) -> int:
    """Count finished weeks, write one line for each, fill in the real number. Returns how many lines were written or completed."""
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    await db.conn.executescript(TABLES + HEARD_TABLE)
    first = (await _rows(db, "SELECT MIN(hour) FROM ships_heard"))[0][0]
    if not first:
        return 0
    week = now.date() - timedelta(days=(now.weekday() - 4) % 7)
    if now < ready(week):
        week -= timedelta(days=7)
    counted = {r[0] for r in await _rows(db, "SELECT week FROM wednesday_ships WHERE version=?", (VERSION,))}
    written = {r[0] for r in await _rows(db, "SELECT week FROM wednesday_lines WHERE version=?", (VERSION,))}
    weeks = [w for w in (week - timedelta(days=7 * i) for i in range(4, -1, -1)) if first < _iso(window(w)[1])]
    for w in weeks:
        if w.isoformat() not in counted:
            await _count(db, w)
    await db.conn.commit()
    ships = {date.fromisoformat(r[0]): r[1] - r[2] for r in await _rows(db, "SELECT week, sea, exports FROM wednesday_ships WHERE version=? AND whole=1", (VERSION,))}
    open_lines = [date.fromisoformat(r[0]) for r in await _rows(db, "SELECT week FROM wednesday_lines WHERE version=? AND counted=1 AND actual IS NULL", (VERSION,))]
    numbers: Optional[dict[date, float]] = None
    done = 0
    for w in weeks:
        if w.isoformat() in written:
            continue
        late, why, g = now >= due(w), "", None
        have = sum(w - timedelta(days=7 * i) in ships for i in range(1, BACK + 1))
        if late:
            why = "saved too late, the official number was already due"
        elif w not in ships:
            why = "the feed was silent for too long"
        elif have < NEED_BEFORE:
            why = f"only {have} of {NEED_BEFORE} earlier weeks of ships to compare with"
        else:
            sound, text = await ears(db, now)
            if not sound:
                why = text
            else:
                numbers = numbers or await get()
                if w in numbers:
                    why = "the official number was already out"
                elif (g := guesses(w, ships, numbers)) is None:
                    continue                                  # last week's official number is not out yet: try again next hour
        g = g or {}
        keys = ("ship", "blend", "plain", "j3", *RIVALS)
        await db.conn.execute(f"INSERT INTO wednesday_lines (version,week,saved,due,late,counted,why,{','.join(keys)}) VALUES ({','.join('?' * (7 + len(keys)))})",
                              (VERSION, w.isoformat(), _iso(now), _iso(due(w)), int(late), int(bool(g)), why, *(g.get(k) for k in keys)))
        done += 1
    if any(now >= due(w) for w in open_lines):
        numbers = numbers or await get()
        for w in open_lines:
            if w in numbers:
                await db.conn.execute("UPDATE wednesday_lines SET actual=?, seen=? WHERE version=? AND week=? AND actual IS NULL", (numbers[w], _iso(now), VERSION, w.isoformat()))
                done += 1
    await db.conn.commit()
    return done


async def status(db: Any, live: bool) -> dict[str, Any]:
    if not live:
        return {"stage": "off", "lines": []}
    await db.conn.executescript(TABLES)
    lines = [dict(r) for r in await _rows(db, "SELECT * FROM wednesday_lines WHERE version=? ORDER BY week DESC", (VERSION,))]
    v = verdict(lines)
    stage = "done" if v["passed"] is not None else "running" if any(r["counted"] for r in lines) else "learning"
    return {"stage": stage, "need": NEED_WEEKS, "not_counted": sum(not r["counted"] for r in lines), "lines": lines[:8], **v}
