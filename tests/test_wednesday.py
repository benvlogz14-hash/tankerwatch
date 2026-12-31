"""The Wednesday number: one line for every week, saved before the official number or not counted, never changed, no verdict early."""
import asyncio
import random
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from tankerwatch.analytics import berths
from tankerwatch.analytics import wednesday as wed
from tankerwatch.db import Database
from tankerwatch.models import Position, VesselStatic

FRI = date(2027, 3, 5)
MON = datetime(2027, 3, 8, 13, tzinfo=timezone.utc)
WEEK = timedelta(days=7)
PAGE = """<tr>
 <td class='B6'>&nbsp;&nbsp;2026-Dec</td>
 <td class='B5'>12/04&nbsp;</td>
 <td class='B3'>6,444&nbsp;&nbsp;&nbsp;</td>
 <td class='B5'>12/11&nbsp;</td>
 <td class='B3'>5,500&nbsp;&nbsp;&nbsp;</td>
 <td class='B5'>&nbsp;</td>
 <td class='B3'>&nbsp;&nbsp;&nbsp;</td>
 </tr>"""


def test_reads_the_eia_page():
    assert wed.parse(PAGE) == {date(2026, 12, 4): 6444.0, date(2026, 12, 11): 5500.0}


def test_times():
    assert wed.window(FRI) == (datetime(2027, 2, 26, 12, tzinfo=timezone.utc), datetime(2027, 3, 5, 12, tzinfo=timezone.utc))
    assert wed.due(FRI) == datetime(2027, 3, 10, 15, 30, tzinfo=timezone.utc) and wed.due(date(2027, 7, 2)).hour == 14
    assert wed.ready(FRI) < wed.due(FRI)


def _pier():
    """A place where at least three ships unloaded in 2022 and nobody loaded, inside the Gulf box."""
    v = berths.learned()
    la, lo = np.degrees(v["lat"]), np.degrees(v["lon"])
    for i in np.flatnonzero(~v["up"] & (la > 25.5) & (la < 31) & (lo > -98) & (lo < -88)):
        near = 111 * np.hypot(la - la[i], (lo - lo[i]) * .87) < 2.8
        if near.sum() >= 5 and not v["up"][near].any():
            return float(la[i]), float(lo[i])
    raise AssertionError


async def _call(db, ship, end, depth=(15.0, 11.0), source="aisstream", length=250.0):
    """One tanker comes in, lies at the pier for a day, and sails."""
    lat, lon = _pier()
    await db.upsert_vessel(VesselStatic(mmsi=ship, ship_type=80, length_m=length, beam_m=44))
    P = lambda h, k, d, off=0.0, s=5: Position(mmsi=ship, ts=end + timedelta(hours=h), lat=lat + off, lon=lon, sog_kn=k, nav_status=s, draught_m=d, source=source)  # noqa: E731
    await db.add_positions([P(-27, 11, depth[0], -.3, 0), *(P(h, 0, depth[0]) for h in range(-25, -5)), *(P(h, 0, depth[1]) for h in range(-5, 1)), P(2, 11, depth[1], -.3, 0)])


async def _fill(db, weeks=6, ships=3, hole=None):
    """Loaded tankers unloading, twice as many in the last week, and a feed that is heard all the time except on ``hole``."""
    await db.conn.executescript(wed.HEARD_TABLE)
    h = MON.replace(hour=0) - timedelta(days=7 * weeks + 9)
    while h < MON:
        if h.date() != hole:
            await db.conn.execute("INSERT INTO ships_heard VALUES (?,?,?)", (wed._iso(h), "US Gulf coast", 40))
        h += timedelta(hours=1)
    for back in range(weeks):
        for i in range(ships * (2 if back == 0 else 1)):
            await _call(db, 210_000_000 + 100 * back + i, wed.window(FRI - back * WEEK)[0] + timedelta(days=3, hours=i))


def _numbers(last):
    return {last - i * WEEK: 1000.0 + (i % 2) * 400 for i in range(60)}


def _get(last):
    async def get():
        get.calls += 1
        return _numbers(last)
    get.calls = 0
    return get


async def _good(db, now):
    return True, "fine"


def _run(tmp_path, go):
    async def main():
        db = Database(str(tmp_path / "x.sqlite"))
        await db.connect()
        try:
            await go(db)
        finally:
            await db.close()
    asyncio.run(main())


BBL = 4 * 250 * 44 * .9 * 1.025 * 7.33 / 1000 / 7            # one ship, thousand barrels a day


def test_a_whole_week(tmp_path):
    async def go(db):
        await _fill(db)
        t = wed.window(FRI)[0] + timedelta(days=2)
        await _call(db, 210_900_001, t, source="simulator")
        await _call(db, 210_900_002, t, length=183.0)         # too small for crude
        await _call(db, 210_900_003, t, depth=(9.0, 14.0))    # loads: counts against the imports
        before = _get(FRI - WEEK)
        await wed.step(db, MON - timedelta(hours=2), before, _good)
        assert before.calls == 0 and (await wed.status(db, True))["lines"][0]["week"] == "2027-02-26"         # before Monday noon: only older weeks
        await wed.step(db, MON, before, _good)
        g = (await wed.status(db, True))["lines"][0]
        assert (g["week"], g["counted"], g["late"], g["why"]) == ("2027-03-05", 1, 0, "")
        assert g["saved"] == wed._iso(MON) and g["due"] == "2027-03-10T15:30:00+00:00"
        n = [1000, 1400] * 7
        a13, a4 = sum(n[:13]) / 13, 1200
        ship = .5 * (6 - 5 / 4 - 3) * BBL
        assert g["ship"] == pytest.approx(ship) and g["j3"] == pytest.approx(a13 + ship) and g["average4"] == a4 and g["last_week"] == 1000 and g["last_year"] == 1400
        plain = a13 - 29.7205 - .0188 * (1000 - a13) + .3457 * (a4 - a13)
        blend = a13 - 11.1764 - .0866 * (1000 - a13) + .3497 * (a4 - a13) + 1.6555 * ship
        assert g["plain"] == pytest.approx(plain) and g["blend"] == pytest.approx(blend)
        await wed.step(db, MON + timedelta(hours=1), before, _good)
        assert before.calls == 1                              # nothing to ask for until Wednesday
        await wed.step(db, MON + timedelta(days=2, hours=3), _get(FRI), _good)
        h = (await wed.status(db, True))["lines"][0]
        assert h["actual"] == 1000 and {k: h[k] for k in ("saved", "blend", "j3", "plain")} == {k: g[k] for k in ("saved", "blend", "j3", "plain")}
    _run(tmp_path, lambda db: go(db))


@pytest.mark.parametrize("case, why", [("late", "too late"), ("out", "already out"), ("hole", "silent"), ("ears", "gas ships off"), ("new", "earlier weeks")])
def test_written_down_as_not_counted(tmp_path, case, why):
    async def bad(db, now):
        return False, "gas ships off"

    async def go(db):
        await _fill(db, weeks=3 if case == "new" else 6, hole=FRI - timedelta(days=3) if case == "hole" else None)
        now = wed.due(FRI) if case == "late" else MON
        await wed.step(db, now, _get(FRI if case in ("late", "out") else FRI - WEEK), bad if case == "ears" else _good)
        s = await wed.status(db, True)
        g = s["lines"][0]
        assert g["week"] == "2027-03-05" and why in g["why"] and g["blend"] is None and g["counted"] == 0 and g["late"] == (case == "late")
        assert s["finished"] == 0 and s["stage"] == "learning" and s["not_counted"] == len(s["lines"])
        await wed.step(db, MON + timedelta(days=2, hours=4), _get(FRI), _good)
        assert (await wed.status(db, True))["lines"] == s["lines"]                 # it stays that way
    _run(tmp_path, go)


def test_waits_when_last_weeks_number_is_missing(tmp_path):
    async def go(db):
        await _fill(db)
        await wed.step(db, MON, _get(FRI - 2 * WEEK), _good)
        assert (await wed.status(db, True))["lines"][0]["week"] == "2027-02-26"
        await wed.step(db, MON + timedelta(hours=1), _get(FRI - WEEK), _good)
        assert (await wed.status(db, True))["lines"][0]["counted"] == 1
    _run(tmp_path, go)


def _record(right, n=wed.NEED_WEEKS):
    rows, rng = [], random.Random(3)
    for i in range(n):
        real = 300 * ((i * 7) % 5 - 2)
        ship = (real if right else 300 * rng.randint(-2, 2)) * .5
        rows.append({"week": f"{i:03}", "counted": 1, "actual": 1000.0 + real, "ship": ship, "blend": 1000 + 1.6555 * ship, "j3": 1000 + ship, "plain": 990.0,
                     "average13": 1000.0, "last_week": 1900.0, "last_year": 100.0, "average4": 1010.0})
    return rows


def test_verdict():
    good = wed.verdict(_record(True))
    assert good["passed"] is True
    assert wed.verdict(_record(False))["passed"] is False
    assert wed.verdict(_record(True, wed.NEED_WEEKS - 1))["passed"] is None
    more = [dict(r, week="z" + r["week"], blend=0.0) for r in _record(True)] + [dict(r, counted=0, blend=0.0) for r in _record(True)]
    assert wed.verdict(_record(True) + more) == good                               # the first 52 counted weeks decide, for good


def test_off_outside_live_mode_and_away_from_money():
    assert asyncio.run(wed.status(None, False))["stage"] == "off"
    root = Path(wed.__file__).parents[1]
    for name in ("wednesday.py", "berths.py", "gas_count.py"):
        text = (root / "analytics" / name).read_text()
        assert not re.search(r"\b(broker|place_order|submit\w*|bot|orders?)\b", text), name
    users = {p.name for p in root.rglob("*.py") if "wednesday" in p.read_text(encoding="utf-8")}
    assert users == {"wednesday.py", "gas_count.py", "api_race.py", "scheduler.py", "aisstream.py"}           # not the signal, not the trading
