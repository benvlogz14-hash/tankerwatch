"""Ship pulse: counts are right, a silent receiver is no event, trades only use later prices, old lines never change, no orders."""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tankerwatch.db import Database
from tankerwatch.models import CargoEstimate, Position, PricePoint
from tankerwatch.trading import pulse

T0 = datetime(2027, 1, 4, 0, tzinfo=timezone.utc)
USUAL = {"heard": 40, "still": 5, "passed": 10}


def test_reading_counts_only_loaded_ships():
    rows = [(1, 26, 56.0, 12), (2, 26, 56.0, 12), (3, 26, 56.0, 0.2), (1, 26, 56.8, 12), (2, 26, 56.8, 12)]
    r = pulse.reading("Hormuz", rows, {1: 2e6, 3: 1e6})
    assert (r["heard"], r["loaded"], r["still"], r["passed"]) == (3, 2, 1, 1)
    assert r["bbl"] == 3e6 and r["bbl_miles_per_hour"] == pytest.approx(2e6 * 12 + 1e6 * 0.2)


@pytest.mark.parametrize("now,want", [
    ({"heard": 40, "still": 5, "passed": 4}, ["quiet"]), ({"heard": 40, "still": 11, "passed": 10}, ["waiting"]),
    ({"heard": 40, "still": 5, "passed": 21}, ["rush"]), ({"heard": 40, "still": 5, "passed": 9}, []),
    ({"heard": 15, "still": 0, "passed": 0}, [])])           # the receiver went silent
def test_events(now, want):
    assert [e[0] for e in pulse.events(now, [USUAL] * pulse.NEED_READINGS)] == want
    assert pulse.events(now, [USUAL] * (pulse.NEED_READINGS - 1)) == []


def test_gain_both_ways_and_never_more_than_the_stake():
    assert pulse.gain("rise", 100, 110) == pytest.approx(0.097) and pulse.gain("fall", 100, 110) == pytest.approx(-0.103)
    assert pulse.gain("fall", 100, 400) == -1.0


def test_a_whole_trade(tmp_path):
    async def go():
        db = Database(str(tmp_path / "x.sqlite")); await db.connect()
        try:
            await db.conn.executescript(pulse.TABLES)
            for h in range(pulse.NEED_READINGS):
                await db.conn.execute("INSERT INTO ship_pulse VALUES (?,?,?,?,?,?,?,?,?)", (pulse.VERSION, pulse._iso(T0 + timedelta(hours=h)), "Hormuz", 10, 10, 0, 8, 0, 0))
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


def test_it_cannot_reach_the_brokers():
    text = Path(pulse.__file__).read_text()
    assert "import" in text and not any(w in text for w in ("broker", "place_order", "submit", "from .bot", "from ..signals"))


def test_off_outside_live_mode():
    assert asyncio.run(pulse.status(None, False))["stage"] == "off"
