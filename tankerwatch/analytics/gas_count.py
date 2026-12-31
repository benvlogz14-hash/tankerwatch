"""Do we hear the US ports well enough to count barrels? A test with a known answer: the gas (LNG) carriers.

Every Thursday the EIA prints how many gas carriers left each US terminal. We count the same ships ourselves. If our count is far off, our oil
count is worth nothing either, and the Wednesday number (``wednesday.py``) writes the week down as not counted. No price, no money.

  our count  a ship with the shape of a gas carrier at one of the seven gas piers for 8 hours or more, lying still at least once; a silence of up to
             48 hours does not end the visit. The same rules as ``results/ships/donald/step0b.py`` (within 3 % of the EIA in 2023, 2024 and 2025)
  sound      over the last 8 weeks the EIA printed: the total within 10 %, and at least 5 of the 8 weeks within 2 ships. On the good tracks of 2023 to 2025
             this holds in 99 % of all 8-week stretches, with one big pier unheard in none (``results/live/gas_mark.txt``)
Plaquemines and Golden Pass opened later. They are read, so that the EIA's sum can be checked, but not counted.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, timezone
from math import cos, hypot, radians
from typing import Any, Optional
from zoneinfo import ZoneInfo

log = logging.getLogger("tankerwatch.gas_count")
NY = ZoneInfo("America/New_York")
SITE = "https://www.eia.gov/naturalgas/weekly/supplement/"          # took the place of the Natural Gas Weekly Update in January 2026
PIERS = {"Sabine Pass": (29.748, -93.870), "Cameron": (30.037, -93.330), "Corpus Christi": (27.885, -97.270), "Freeport": (28.940, -95.310),
         "Calcasieu Pass": (29.775, -93.340), "Cove Point": (38.402, -76.387), "Elba Island": (32.085, -80.997)}
NEWER = ("Plaquemines", "Golden Pass")
SILENCE, STAY, STILL_KN = timedelta(hours=48), timedelta(hours=8), 0.5
WEEKS, TOTAL_OFF, NEAR, NEAR_WEEKS, TOO_OLD = 8, 0.10, 2, 5, timedelta(days=30)
TABLES = """
CREATE TABLE IF NOT EXISTS gas_visits (place TEXT, ship INTEGER, first TEXT, last TEXT, still TEXT, PRIMARY KEY(place, ship, first));
CREATE TABLE IF NOT EXISTS gas_official (week TEXT PRIMARY KEY, ships INTEGER);
"""
_SMALL = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60}
_NUMBER = re.compile(r"\b(\d+|(?:" + "|".join(_TENS) + r")(?:[- ](?:" + "|".join(_SMALL[:9]) + r"))?|" + "|".join(_SMALL) + r")\b", re.I)


def _word(w: str) -> int:
    if w.isdigit():
        return int(w)
    a, _, b = w.lower().replace(" ", "-").partition("-")
    return _TENS[a] + (_SMALL.index(b) + 1 if b else 0) if a in _TENS else _SMALL.index(a) + 1


def parse(page: str) -> dict[str, int]:
    """The EIA's sentence about departed gas carriers -> {terminal: ships}. The terminals must add up to the printed total."""
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]*>|&nbsp;", " ", page))
    total = re.search(r"([A-Za-z]+(?:[- ][a-z]+)?|\d+) (?:LNG )?vessels? (?:left|departed) U\.S\. ports", text)
    where = re.search(r"[^.]*\bSabine Pass\b[^.]*\.", text)
    if not total or not where or not _NUMBER.fullmatch(total[1]):
        raise ValueError("the EIA page about gas carriers looks different")
    out = {}
    for place in (*PIERS, *NEWER):                          # "seven each from Corpus Christi and Plaquemines": the last number before the name
        before, found, _ = where[0].lower().partition(place.lower())
        said = _NUMBER.findall(before) if found else []
        out[place] = _word(said[-1]) if said else 0
    if sum(out.values()) != _word(total[1]):
        raise ValueError(f"the EIA's gas carriers do not add up: {out} against {total[1]}")
    return out


async def fetch(have: set[date], since: date) -> dict[date, int]:
    """{Wednesday the week ended: ships from the seven piers} for the printed weeks after ``since`` that we do not have yet."""
    import httpx
    out: dict[date, int] = {}
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        r = await client.get(SITE + "content/release_dates.json")
        r.raise_for_status()
        d = r.json()
        newest = datetime.strptime(d["data-week-ending"], "%B %d, %Y").date()
        pages = {newest: ""} | {date.fromisoformat(p["data-week-ending"]): "archive/" + p["release-date"].replace("-", "/") + "/" for p in d["past-publications"]}
        for week, folder in sorted(pages.items()):
            if week in have or week <= since:
                continue
            r = await client.get(f"{SITE}{folder}content/bullets_lng_1.html")
            r.raise_for_status()
            try:
                found = parse(r.text)
            except ValueError as e:                         # now and then the EIA leaves the terminals out; that week is skipped
                log.warning("gas ships of %s: %s", week, e)
                continue
            out[week] = sum(found[p] for p in PIERS)
    return out


def pier_at(lat: float, lon: float) -> Optional[str]:
    for name, (y, x) in PIERS.items():
        if hypot((lat - y) * 111.2, (lon - x) * 111.2 * cos(radians(y))) < (1.5 if name == "Freeport" else 3):       # Freeport: a propane pier is close by
            return name
    return None


def gas_shape(length: Optional[float], width: Optional[float]) -> bool:
    return bool(length and width and ((length >= 280 and width <= 55) or (length >= 262 and width < 44)))


class PierWatch:
    """Fed with every ship the stream hears, because the app itself throws gas carriers away. Keeps only visits to the seven piers."""

    def __init__(self) -> None:
        self.gas: dict[int, bool] = {}
        self._new: dict[tuple[str, int], list[Any]] = {}

    def size(self, ship: int, length: Optional[float], width: Optional[float]) -> None:
        if length and width:
            self.gas[ship] = gas_shape(length, width)

    def add(self, ship: int, lat: float, lon: float, knots: float, ts: datetime) -> None:
        if self.gas.get(ship) and (place := pier_at(lat, lon)):
            v = self._new.setdefault((place, ship), [ts, ts, None])
            v[0], v[1] = min(v[0], ts), max(v[1], ts)
            if knots < STILL_KN:
                v[2] = ts if v[2] is None else max(v[2], ts)

    async def store(self, db: Any) -> None:
        if not self._new:
            return
        new, self._new = self._new, {}
        await db.conn.executescript(TABLES)
        for (place, ship), (first, last, still) in new.items():
            r = await (await db.conn.execute("SELECT first, last, still FROM gas_visits WHERE place=? AND ship=? ORDER BY first DESC LIMIT 1", (place, ship))).fetchone()
            a, b, c = _iso(first), _iso(last), still and _iso(still)
            if r and first - datetime.fromisoformat(r[1]) <= SILENCE:
                await db.conn.execute("UPDATE gas_visits SET last=?, still=? WHERE place=? AND ship=? AND first=?",
                                      (max(b, r[1]), max(c or "", r[2] or "") or None, place, ship, r[0]))
            else:
                await db.conn.execute("INSERT OR IGNORE INTO gas_visits VALUES (?,?,?,?,?)", (place, ship, a, b, c))
        await db.conn.commit()


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def week_of(still: datetime) -> date:
    """The Wednesday that ends the EIA's gas week (Thursday to Wednesday, New York days) in which the ship left."""
    d = still.astimezone(NY).date()
    return d + timedelta(days=(2 - d.weekday()) % 7)


def judge(ours: dict[date, int], official: dict[date, int]) -> tuple[Optional[bool], str]:
    """(sound?, why) over the last printed weeks. None: too early to say."""
    weeks = sorted(official)[-WEEKS:]
    if len(weeks) < WEEKS:
        return None, f"only {len(weeks)} of {WEEKS} weeks of gas ships to compare with"
    a, b = sum(ours.get(w, 0) for w in weeks), sum(official[w] for w in weeks)
    near = sum(abs(ours.get(w, 0) - official[w]) <= NEAR for w in weeks)
    text = f"gas ships in {WEEKS} weeks: we counted {a}, the EIA {b}; within {NEAR} in {near} weeks"
    return b > 0 and abs(a / b - 1) <= TOTAL_OFF and near >= NEAR_WEEKS, text


async def check(db: Any, now: datetime, get: Callable[[set[date], date], Awaitable[dict[date, int]]] = fetch) -> tuple[Optional[bool], str]:
    """Read the EIA's newest counts, compare, and say whether our ears are good enough."""
    await db.conn.executescript(TABLES)
    first = (await (await db.conn.execute("SELECT MIN(hour) FROM ships_heard")).fetchone())[0]
    if not first:
        return None, "no ships heard yet"
    begin = week_of(datetime.fromisoformat(first)) + timedelta(days=7)          # one week of run-up, so ships already at the pier are seen whole
    have = {date.fromisoformat(r[0]): r[1] for r in await (await db.conn.execute("SELECT week, ships FROM gas_official")).fetchall()}
    for week, ships in (await get(set(have), begin)).items():
        have[week] = ships
        await db.conn.execute("INSERT OR IGNORE INTO gas_official VALUES (?,?)", (week.isoformat(), ships))
    await db.conn.commit()
    ours: dict[date, int] = {}
    for a, b, still in await (await db.conn.execute("SELECT first, last, still FROM gas_visits WHERE still IS NOT NULL")).fetchall():
        if datetime.fromisoformat(b) - datetime.fromisoformat(a) >= STAY:
            w = week_of(datetime.fromisoformat(still))
            ours[w] = ours.get(w, 0) + 1
    have = {w: n for w, n in have.items() if w > begin}
    if have and now.date() - max(have) > TOO_OLD:
        return None, "the EIA has not printed gas ships for a month"
    return judge(ours, have)
