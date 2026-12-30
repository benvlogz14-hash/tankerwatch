"""Ship pulse: counts are right, a silent receiver is no event, trades only use later prices, old lines never change, no orders."""
import asyncio
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tankerwatch.db import Database
from tankerwatch.models import CargoEstimate, Position, PricePoint
from tankerwatch.trading import pulse

T0 = datetime(2027, 1, 4, 0, tzinfo=timezone.utc)
USUAL = {"heard": 40, "still": 20, "passed": 30}


def test_reading_counts_only_loaded_ships():
    rows = [(1, 26, 56.0, 12), (2, 26, 56.0, 12), (3, 26, 56.0, 0.2), (1, 26, 56.8, 12), (2, 26, 56.8, 12)]
    r = pulse.reading("Hormuz", rows, {1: 2e6, 3: 1e6})
    assert (r["heard"], r["loaded"], r["still"], r["passed"]) == (3, 2, 1, 1)
    assert r["bbl"] == 3e6 and r["bbl_miles_per_hour"] == pytest.approx(2e6 * 12 + 1e6 * 0.2)


@pytest.mark.parametrize("now,want", [
    ({"heard": 40, "still": 20, "passed": 10}, ["quiet"]), ({"heard": 40, "still": 41, "passed": 30}, ["waiting"]),
    ({"heard": 40, "still": 20, "passed": 61}, ["rush"]), ({"heard": 40, "still": 20, "passed": 16}, []),
    ({"heard": 40, "still": 40, "passed": 30}, []),
    ({"heard": 15, "still": 0, "passed": 0}, [])])           # the receiver went silent
def test_events(now, want):
    assert [e[0] for e in pulse.events(now, [USUAL] * pulse.NEED_READINGS)] == want
    assert pulse.events(now, [USUAL] * (pulse.NEED_READINGS - 1)) == []


def test_a_small_anchorage_is_never_an_event():
    assert pulse.events({"heard": 40, "still": 60, "passed": 30}, [dict(USUAL, still=19)] * pulse.NEED_READINGS) == []


def test_gain_both_ways_and_never_more_than_the_stake():
    assert pulse.gain("rise", 100, 110) == pytest.approx(0.097) and pulse.gain("fall", 100, 110) == pytest.approx(-0.103)
    assert pulse.gain("fall", 100, 400) == -1.0


def test_a_whole_trade(tmp_path):
    async def go():
        db = Database(str(tmp_path / "x.sqlite")); await db.connect()
        try:
            await db.conn.executescript(pulse.TABLES)
            await db.conn.executescript(pulse.HEARD_TABLE)
            for h in range(pulse.NEED_READINGS):
                await db.conn.execute("INSERT INTO pulse_readings VALUES (?,?,?,?,?,?,?,?,?,1)", (pulse.VERSION, pulse._iso(T0 + timedelta(hours=h)), "Hormuz", 10, 10, 0, 20, 0, 0))
                await db.conn.execute("INSERT INTO ships_heard VALUES (?,?,?)", (pulse._iso(T0 + timedelta(hours=h)), "Hormuz", 50))
            now = T0 + timedelta(hours=pulse.NEED_READINGS, minutes=5)
            await db.add_positions([Position(mmsi=i, ts=now - timedelta(hours=1), lat=26, lon=56, sog_kn=10, source="aisstream") for i in range(1, 9)]
                                   + [Position(mmsi=i, ts=now - timedelta(hours=1), lat=26, lon=56, sog_kn=10, source="simulator") for i in range(20, 60)])
            await db.add_cargo([CargoEstimate(mmsi=i, ts=now - timedelta(hours=1), cargo_bbl=1e6, laden_fraction=1, state="laden", method="draught", confidence=.9) for i in range(1, 9)])
            usd = lambda h, p, kind="5m": PricePoint(symbol="USO", ts=now + timedelta(hours=h), close=p, source=f"yahoo:{kind}")  # noqa: E731
            await db.add_prices([usd(-1, 90), usd(1, 95, "1d")])
            assert await pulse.step(db, now) == 1
            assert await pulse.step(db, now + timedelta(minutes=10)) == 0       # same hour: nothing twice
            s = await pulse.status(db, True)
            assert s["places"][0]["heard"] in (0, 8) and s["trades"][0]["event"] == "quiet" and s["trades"][0]["entry"] is None   # an older price or a day price never counts
            await db.add_prices([usd(2, 100), usd(3, 101), usd(60, 104), usd(75, 110), usd(80, 200)])
            await pulse.step(db, now + timedelta(hours=81))
            t = [t for t in (await pulse.status(db, True))["trades"] if t["exit"]][0]
            assert (t["entry"], t["exit"]) == (100, 110) and t["gain"] == pytest.approx(0.097)
            for table in ("orders", "fills"):
                assert (await (await db.conn.execute(f"SELECT COUNT(*) FROM {table}")).fetchone())[0] == 0
        finally:
            await db.close()
    asyncio.run(go())


def test_ships_swinging_at_fujairah_do_not_pass_hormuz():
    rows = [(1, 25.15, 56.38, 0.4), (1, 25.15, 56.43, 0.4), (2, 26.3, 56.0, 12), (2, 26.0, 56.8, 12), (2, 25.3, 56.3, 1)]
    r = pulse.reading("Hormuz", rows, {1: 2e6, 2: 1e6})
    assert r["passed"] == 1 and r["still"] == 1 and r["heard"] == 2


def test_a_gap_in_the_feed_is_no_empty_strait(tmp_path):
    async def go():
        db = Database(str(tmp_path / "x.sqlite")); await db.connect()
        try:
            await db.conn.executescript(pulse.HEARD_TABLE)
            now = T0 + timedelta(days=5, minutes=5)
            assert not await pulse.unbroken(db, "Suez", now)                     # nothing heard yet
            for h in range(1, 101):
                await db.conn.execute("INSERT INTO ships_heard VALUES (?,?,?)", (pulse._iso(T0 + timedelta(days=5, hours=-h)), "Suez", 60))
            assert await pulse.unbroken(db, "Suez", now)
            assert not await pulse.unbroken(db, "Hormuz", now)                   # each place for itself
            for ships, fine in ((31, True), (29, False)):
                await db.conn.execute("UPDATE ships_heard SET ships=? WHERE hour=?", (ships, pulse._iso(T0 + timedelta(days=5, hours=-20))))
                assert await pulse.unbroken(db, "Suez", now) is fine
            await db.conn.execute("UPDATE ships_heard SET ships=57 WHERE hour=?", (pulse._iso(T0 + timedelta(days=5, hours=-20)),))
            assert await pulse.unbroken(db, "Suez", now)                         # a restart of a few minutes is no gap
            await db.conn.execute("DELETE FROM ships_heard WHERE hour=?", (pulse._iso(T0 + timedelta(days=5, hours=-20)),))
            assert not await pulse.unbroken(db, "Suez", now)                     # the computer slept for an hour
            assert await pulse.unbroken(db, "Suez", now + timedelta(hours=5)) is False
        finally:
            await db.close()
    asyncio.run(go())


def test_the_time_of_day_is_no_event():
    """Convoys: nearly all ships pass between 04 and 14 o'clock. Counted over a whole day nothing changes."""
    hourly = [2 if 4 <= h % 24 < 14 else 0 for h in range(400)]
    counts = [{"heard": 40, "still": 0, "passed": sum(hourly[h - pulse.PASS_H:h])} for h in range(pulse.PASS_H, 400)]
    assert not any(pulse.events(counts[i], counts[i - pulse.NEED_READINGS:i]) for i in range(pulse.NEED_READINGS, len(counts)))


def test_steady_random_traffic_is_hardly_ever_an_event():
    """Ships arrive by pure chance at a steady rate, evenly or in convoys. Whoever shortens PASS_H or lowers CHANCE sees this fail."""
    rng = random.Random(1)
    for per_day in (10, 20, 40):
        for convoys in (False, True):
            weight = [(2.2 if 4 <= h < 14 else 0.14) if convoys else 1.0 for h in range(24)]
            days, found, last = 60, 0, {}
            ships = [int(24 * (day + t)) for day in range(days) for t in _arrivals(rng, per_day, weight)]
            hourly = [0] * (days * 24)
            for h in ships:
                hourly[h] += 1
            counts = [{"heard": 40, "still": 0, "passed": sum(hourly[h - pulse.PASS_H:h])} for h in range(pulse.PASS_H, days * 24)]
            for i in range(pulse.NEED_READINGS, len(counts)):
                for event, _, _ in pulse.events(counts[i], counts[max(0, i - pulse.USUAL_DAYS * 24):i]):
                    if i - last.get(event, -999) >= pulse.HOLD_H:
                        last[event] = i
                        found += 1
            assert found <= 1, (per_day, convoys, found)


def _arrivals(rng, per_day, weight):
    """Moments of one day (0 to 1): each of many ships comes on its own, with a small chance."""
    n = sum(rng.random() < per_day / 400 for _ in range(400))
    return [(h + rng.random()) / 24 for h in rng.choices(range(24), weight, k=n)]


def test_it_cannot_reach_the_brokers():
    text = Path(pulse.__file__).read_text()
    assert "import" in text and not any(w in text for w in ("broker", "place_order", "submit", "from .bot", "from ..signals"))


def test_off_outside_live_mode():
    assert asyncio.run(pulse.status(None, False))["stage"] == "off"
