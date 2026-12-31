"""The Wednesday number: only real arrivals count, no guess after the number is out, holes are no empty ports, no verdict early."""
import asyncio
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from tankerwatch.analytics import wednesday as wed
from tankerwatch.db import Database
from tankerwatch.models import CargoEstimate, Position, VesselStatic

FRI = date(2027, 3, 5)
SAT = datetime(2027, 3, 6, 6, tzinfo=timezone.utc)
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


def test_an_arrival_is_a_ship_that_was_away():
    t = lambda d: wed._iso(SAT + timedelta(days=d))  # noqa: E731
    rows = sorted([(1, t(-4)), (1, t(1)), (1, t(2)), (2, t(3)), (2, t(9)), (3, t(-4)), (3, t(3))], key=lambda r: r[1])
    #  1 was there 5 days before exactly: still the same visit.   2 is new, and comes once.   3 was gone for 7 days.
    assert set(wed.arrivals(rows, t(0))) == {2, 3} and wed.arrivals(rows, t(0))[2] == t(3)


async def _fill(db, weeks=6, ships=10, hole=None):
    """Loaded tankers arriving off Houston, one group a week, and a feed that is heard all the time except on ``hole``."""
    await db.conn.executescript(wed.HEARD_TABLE)
    h = SAT - timedelta(days=60)
    while h < SAT:
        if hole is None or h.date() != hole:
            await db.conn.execute("INSERT INTO ships_heard VALUES (?,?,?)", (wed._iso(h.replace(minute=0)), "US Gulf coast", 40))
        h += timedelta(hours=1)
    n = 0
    for back in range(weeks):
        t = wed.window(FRI - timedelta(days=7 * back))[0] + timedelta(days=2)
        for _ in range(ships * (2 if back == 0 else 1)):
            n += 1
            await _ship(db, 200_000_000 + n, t)
    return n


async def _ship(db, mmsi, t, cls="VLCC", state="laden", source="aisstream"):
    await db.upsert_vessel(VesselStatic(mmsi=mmsi, vessel_class=cls))
    await db.add_positions([Position(mmsi=mmsi, ts=t + timedelta(hours=k), lat=29, lon=-94, sog_kn=0, source=source) for k in (0, 20)])
    await db.add_cargo([CargoEstimate(mmsi=mmsi, ts=t, cargo_bbl=7e5, laden_fraction=1, state=state, method="draught", confidence=.9)])


def _numbers(last):
    return {last - timedelta(days=7 * i): 6000.0 + (i % 2) * 400 for i in range(60)}


def _run(tmp_path, go):
    async def main():
        db = Database(str(tmp_path / "x.sqlite"))
        await db.connect()
        try:
            await go(db)
        finally:
            await db.close()
    asyncio.run(main())


def test_a_whole_guess(tmp_path):
    async def go(db):
        await _fill(db)
        t = wed.window(FRI)[0] + timedelta(days=2)
        await _ship(db, 366_000_001, t)                       # US flag: oil from Alaska
        await _ship(db, 210_000_001, t, cls="MR")             # too small for crude
        await _ship(db, 210_000_002, t, state="ballast")      # comes to load
        await _ship(db, 210_000_003, t, source="simulator")
        calls = []

        async def before():
            calls.append(1)
            return _numbers(FRI - timedelta(days=7))

        async def after():
            return _numbers(FRI)

        await wed.step(db, SAT, before)
        s = await wed.status(db, True)
        assert s["weeks"][0]["ships"] == 20 and s["weeks"][1]["ships"] == 10 and s["whole_weeks"] == 5
        g = s["guesses"][0]
        assert g["average"] == 6200 and g["last_week"] == 6000 and g["guess"] == pytest.approx(6200 + .5 * 10 * 700 / 7)
        await wed.step(db, SAT + timedelta(hours=1), before)
        assert len(calls) == 1                                # nothing to ask for until Wednesday
        await wed.step(db, SAT + timedelta(days=4, hours=9), after)
        g = (await wed.status(db, True))["guesses"][0]
        assert g["actual"] == 6000 and g["guess"] == pytest.approx(6700)
    _run(tmp_path, go)


def test_a_silent_ship_has_not_arrived(tmp_path):
    async def go(db):
        n = await _fill(db)
        t, long_ago = wed.window(FRI)[0] + timedelta(days=2), timedelta(days=20)
        for ship, lat, knots in ((1, 29.0, 0.1), (2, 27.0, 0.1), (3, 29.0, 11.0)):      # same spot; another spot; sailed away and came back
            await db.add_positions([Position(mmsi=210_000_000 + ship, ts=t - long_ago, lat=lat, lon=-94, sog_kn=knots, source="aisstream")])
            await _ship(db, 210_000_000 + ship, t)
        assert n and await wed.step(db, SAT, lambda: _later())
        assert (await wed.status(db, True))["weeks"][0]["ships"] == 20 + 2

    async def _later():
        return _numbers(FRI - timedelta(days=7))
    _run(tmp_path, go)


def test_no_guess_once_the_number_is_out(tmp_path):
    async def go(db):
        await _fill(db)

        async def out():
            return _numbers(FRI)
        await wed.step(db, SAT, out)
        assert (await wed.status(db, True))["guesses"] == []
    _run(tmp_path, go)


def test_a_day_without_the_feed_spoils_the_week(tmp_path):
    async def go(db):
        await _fill(db, hole=FRI - timedelta(days=3))

        async def never():
            raise AssertionError("no reason to ask the EIA")
        await wed.step(db, SAT, never)
        s = await wed.status(db, True)
        assert s["guesses"] == [] and s["whole_weeks"] == 0 and s["weeks"][1]["whole"] == 1
    _run(tmp_path, go)


def _record(right, n=wed.NEED_GUESSES):
    rows, rng = [], random.Random(3)
    for i in range(n):
        truth = 6000 + 500 * ((i * 7) % 5 - 2)
        other = 6000 + 500 * rng.randint(-2, 2)
        rows.append({"week": f"{i:03}", "actual": float(truth), "average": 6000.0, "last_week": 6900.0, "last_year": 5100.0,
                     "guess": 6000 + .5 * ((truth if right else other) - 6000)})
    return rows


def test_verdict():
    assert wed.verdict(_record(True))["passed"] is True
    assert wed.verdict(_record(False))["passed"] is False
    assert wed.verdict(_record(True, wed.NEED_GUESSES - 1))["passed"] is None
    late = _record(True) + [dict(r, week="z" + r["week"], guess=0.0) for r in _record(True)]
    assert wed.verdict(late) == wed.verdict(_record(True))    # the first 26 decide, for good


def test_off_outside_live_mode_and_away_from_money():
    assert asyncio.run(wed.status(None, False))["stage"] == "off"
    text = Path(wed.__file__).read_text()
    assert not any(w in text for w in ("broker", "place_order", "submit", "bot"))
