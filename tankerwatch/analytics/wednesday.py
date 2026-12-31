"""The Wednesday number: can our ships tell how much crude oil the US imported, before the government says so?

Every Wednesday the EIA (the US energy office) publishes last week's crude imports. From Saturday on this module writes down a guess made from
the loaded tankers we saw arriving, and later puts the real number next to it. No price, no bet, no account. If the ships cannot count
barrels, they cannot know the price either.

Everything is fixed before the first real ship was seen. Changing a number means a new VERSION and a new, empty record:
  arrival  a big crude tanker (Aframax or larger, not under US flag, because those carry oil from Alaska) shows up loaded in a US port area
           where it was not in the 5 days before. A ship last heard lying still and heard again at the same spot was silent, not away: 12 times a
           year the anchored oil factory TURRITELLA would have come in full. Counted from Thursday to Thursday, two days before the EIA's own week, for the unloading.
  guess    average of the last 4 published weeks + half of (barrels that arrived - their average in those same 4 weeks)
  rivals   last week's number, the same week last year, and the plain average of the last 4 weeks
  verdict  after 26 guesses: the smallest average miss of all four, AND better than 95 % of 1,000 copies with the ship part dealt to other weeks
The third rival is needed: the plain average alone beats the first two in 9 of 10 half-years (``results/live/wednesday_power.txt``).
A guess is only written while the EIA page does not show that week yet, and a written line never changes.
A week only counts if the feed was heard on each of its days and the 5 days before. The computer may sleep at night, but not for a whole day.
"""
from __future__ import annotations

import logging
import random
import re
from datetime import date, datetime, time, timedelta, timezone
from statistics import mean
from typing import Any, Awaitable, Callable, Iterable, Optional

from ..trading.pulse import HEARD_TABLE
from .voyages import distance_nm

log = logging.getLogger("tankerwatch.wednesday")

VERSION = 2                      # 2: a silent ship at the same spot has not arrived. Changed before any real week was counted
URL = "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s=WCRIMUS2&f=W"
STILL_KN, SAME_SPOT_NM = 1.0, 5.4            # 10 km
AWAY_DAYS, SHARE, WEEKS_BACK, NEED_GUESSES, COPIES, MIN_HOURS = 5, 0.5, 4, 26, 1000, 6
CRUDE_CLASSES = ("VLCC", "SUEZMAX", "AFRAMAX")
US_FLAG = ("303", "338", "366", "367", "368", "369")          # first three digits of the ship's radio number
#: name -> (south, north, west, east). Drawn from the map, not yet checked against real tracks.
AREAS: dict[str, tuple[float, float, float, float]] = {
    "US Gulf coast": (25.5, 31.0, -98.0, -88.0),
    "Delaware and New York": (38.4, 40.9, -75.8, -73.5),
    "Los Angeles": (33.3, 34.1, -118.9, -117.9),
    "San Francisco": (37.3, 38.3, -123.0, -121.9),
    "Puget Sound": (48.3, 49.0, -122.85, -122.3),             # stays east of the way out of Vancouver
}
TABLES = """
CREATE TABLE IF NOT EXISTS wednesday_arrivals (version INTEGER, week TEXT, ships INTEGER, bbl REAL, whole INTEGER, PRIMARY KEY(version, week));
CREATE TABLE IF NOT EXISTS wednesday_guesses (version INTEGER, week TEXT, made TEXT, guess REAL, last_week REAL, last_year REAL, average REAL,
  actual REAL, seen TEXT, PRIMARY KEY(version, week));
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
    import httpx
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        r = await client.get(URL)
        r.raise_for_status()
    numbers = parse(r.text)
    if len(numbers) < 60:
        raise ValueError("the EIA page looks different, no numbers found")
    return numbers


def window(week: date) -> tuple[datetime, datetime]:
    """The seven days whose arrivals belong to the EIA week that ended on this Friday (05:00 UTC is midnight in New York)."""
    end = datetime.combine(week - timedelta(days=1), time(5), timezone.utc)
    return end - timedelta(days=7), end


def arrivals(rows: Iterable[tuple[int, str]], start: str, away: timedelta = timedelta(days=AWAY_DAYS)) -> dict[int, str]:
    """``rows``: (ship, time) of every position in the areas, oldest first, beginning ``away`` before ``start``. -> ship: when it arrived."""
    last: dict[int, str] = {}
    out: dict[int, str] = {}
    for ship, ts in rows:
        if ts >= start and ship not in out and (ship not in last or datetime.fromisoformat(ts) - datetime.fromisoformat(last[ship]) > away):
            out[ship] = ts
        last[ship] = ts
    return out


def verdict(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Average miss of the guess and its rivals over the first 26 finished guesses, and the share of dealt-out copies it beats."""
    rows = sorted((r for r in rows if r["actual"] is not None), key=lambda r: r["week"])[:NEED_GUESSES]
    if not rows:
        return {"finished": 0, "miss": {}, "beats_copies": None, "passed": None}
    miss = {k: mean(abs(r[k] - r["actual"]) for r in rows) for k in ("guess", "last_week", "last_year", "average")}
    if len(rows) < NEED_GUESSES:
        return {"finished": len(rows), "miss": miss, "beats_copies": None, "passed": None}
    ship, rng, worse = [r["guess"] - r["average"] for r in rows], random.Random(1), 0
    for _ in range(COPIES):
        rng.shuffle(ship)
        worse += mean(abs(r["average"] + s - r["actual"]) for r, s in zip(rows, ship)) > miss["guess"]
    best = all(miss["guess"] < miss[k] for k in ("last_week", "last_year", "average"))
    return {"finished": len(rows), "miss": miss, "beats_copies": worse / COPIES, "passed": best and worse / COPIES >= 0.95}


async def _rows(db: Any, sql: str, args: tuple = ()) -> list[Any]:
    return list(await (await db.conn.execute(sql, args)).fetchall())


async def _heard_all_days(db: Any, start: datetime, end: datetime) -> bool:
    marks = ",".join("?" * len(AREAS))
    hours = {r[0] for r in await _rows(db, f"SELECT DISTINCT hour FROM ships_heard WHERE place IN ({marks}) AND ships>0 AND hour>=? AND hour<?",
                                       (*AREAS, _iso(start), _iso(end)))}
    days = [sum(_iso(start + timedelta(days=d, hours=h)) in hours for h in range(24)) for d in range((end - start).days)]
    return min(days) >= MIN_HOURS


async def _never_left(db: Any, ship: int, ts: str) -> bool:
    """Was the ship lying still when last heard, however long ago, and is it heard again at the same spot?"""
    r = await _rows(db, "SELECT lat, lon, sog_kn FROM positions WHERE mmsi=? AND ts<=? AND source!='simulator' ORDER BY ts DESC LIMIT 2", (ship, ts))
    return len(r) == 2 and r[1][2] is not None and r[1][2] < STILL_KN and distance_nm(r[0][0], r[0][1], r[1][0], r[1][1]) <= SAME_SPOT_NM


async def _count(db: Any, week: date) -> None:
    """Write down one week's arrivals."""
    start, end = window(week)
    early = start - timedelta(days=AWAY_DAYS)
    where = " OR ".join("(p.lat BETWEEN ? AND ? AND p.lon BETWEEN ? AND ?)" for _ in AREAS)
    rows = await _rows(db, f"SELECT p.mmsi, p.ts FROM positions p JOIN vessels v ON v.mmsi=p.mmsi WHERE p.ts>=? AND p.ts<? AND p.source!='simulator' "
                           f"AND v.vessel_class IN ({','.join('?' * len(CRUDE_CLASSES))}) AND ({where}) ORDER BY p.ts",
                       (_iso(early), _iso(end), *CRUDE_CLASSES, *(x for box in AREAS.values() for x in box)))
    ships = barrels = 0
    for ship, ts in arrivals([tuple(r) for r in rows if not str(r[0]).startswith(US_FLAG)], _iso(start)).items():
        if await _never_left(db, ship, ts):
            continue
        t = datetime.fromisoformat(ts)
        c = await _rows(db, "SELECT cargo_bbl, state FROM cargo WHERE mmsi=? AND replay_id IS NULL AND ts>=? AND ts<=? ORDER BY ts DESC LIMIT 1",
                        (ship, _iso(t - timedelta(days=10)), _iso(t + timedelta(hours=6))))
        if c and c[0][1] == "laden" and c[0][0]:
            ships, barrels = ships + 1, barrels + float(c[0][0])
    await db.conn.execute("INSERT INTO wednesday_arrivals VALUES (?,?,?,?,?)", (VERSION, week.isoformat(), ships, barrels, int(await _heard_all_days(db, early, end))))


async def step(db: Any, now: Optional[datetime] = None, get: Callable[[], Awaitable[dict[date, float]]] = fetch) -> int:
    """Count finished weeks, write the guess, fill in the real number. Returns how many lines were written or completed."""
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    await db.conn.executescript(TABLES + HEARD_TABLE)
    done = 0
    today = (now - timedelta(hours=5)).date()
    week = today - timedelta(days=(today.weekday() - 4) % 7 or 7)      # the last Friday that is over
    known = {r[0] for r in await _rows(db, "SELECT week FROM wednesday_arrivals WHERE version=?", (VERSION,))}
    first = await _rows(db, "SELECT MIN(hour) FROM ships_heard")
    for back in range(WEEKS_BACK, -1, -1):
        w = week - timedelta(days=7 * back)
        if w.isoformat() not in known and first[0][0] and first[0][0] < _iso(window(w)[1]):
            await _count(db, w)
            done += 1
    await db.conn.commit()
    before = [week - timedelta(days=7 * i) for i in range(1, WEEKS_BACK + 1)]
    bbl = {r[0]: r[1] for r in await _rows(db, "SELECT week, bbl FROM wednesday_arrivals WHERE version=? AND whole=1", (VERSION,))}
    due = all(w.isoformat() in bbl for w in (week, *before)) and not await _rows(db, "SELECT 1 FROM wednesday_guesses WHERE version=? AND week=?", (VERSION, week.isoformat()))
    waiting = [r[0] for r in await _rows(db, "SELECT week FROM wednesday_guesses WHERE version=? AND actual IS NULL", (VERSION,))
               if now >= datetime.combine(date.fromisoformat(r[0]) + timedelta(days=5), time(14), timezone.utc)]     # Wednesday, 9 in New York
    if not due and not waiting:
        return done
    numbers = await get()
    for w in waiting:
        if (n := numbers.get(date.fromisoformat(w))) is not None:
            await db.conn.execute("UPDATE wednesday_guesses SET actual=?, seen=? WHERE version=? AND week=? AND actual IS NULL", (n, _iso(now), VERSION, w))
            done += 1
    year_ago = numbers.get(week - timedelta(days=364))
    if due and week not in numbers and year_ago is not None and all(w in numbers for w in before):
        average = mean(numbers[w] for w in before)
        ships = (bbl[week.isoformat()] - mean(bbl[w.isoformat()] for w in before)) / 7 / 1000
        await db.conn.execute("INSERT INTO wednesday_guesses (version,week,made,guess,last_week,last_year,average) VALUES (?,?,?,?,?,?,?)",
                              (VERSION, week.isoformat(), _iso(now), average + SHARE * ships, numbers[before[0]], year_ago, average))
        done += 1
    await db.conn.commit()
    return done


async def status(db: Any, live: bool) -> dict[str, Any]:
    if not live:
        return {"stage": "off", "guesses": []}
    await db.conn.executescript(TABLES)
    guesses = [dict(r) for r in await _rows(db, "SELECT * FROM wednesday_guesses WHERE version=? ORDER BY week DESC", (VERSION,))]
    weeks = [dict(r) for r in await _rows(db, "SELECT week, ships, bbl, whole FROM wednesday_arrivals WHERE version=? ORDER BY week DESC LIMIT 5", (VERSION,))]
    whole = 0
    for w in weeks:
        if not w["whole"]:
            break
        whole += 1
    v = verdict(guesses)
    stage = "done" if v["passed"] is not None else "running" if guesses else "learning"
    return {"stage": stage, "weeks": weeks, "whole_weeks": whole, "need_weeks": WEEKS_BACK + 1, "need": NEED_GUESSES, "guesses": guesses[:8], **v}
