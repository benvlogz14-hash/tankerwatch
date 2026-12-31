"""The gas ship count: reads the EIA's sentence, sees the same visits, and says no when our ears are bad."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest

from tankerwatch.analytics import gas_count as gas
from tankerwatch.db import Database
from tankerwatch.ingest.aisstream import AISStreamConnector

PAGE = """<li>The LNG-carrying capacity of vessels departing U.S. ports was 134 Bcf, up 1 Bcf.</li><li>Thirty-five LNG vessels left U.S. ports, unchanged.</li>
<li>Nine vessels departed from Sabine Pass, seven from Plaquemines, six from  Corpus Christi, four each from Freeport and Cameron, three from Calcasieu pass,
and one each from Cove Point and Golden Pass.</li><li>The new Golden Pass LNG terminal exported its first cargo.</li>"""
T = datetime(2027, 3, 1, tzinfo=timezone.utc)


def test_reads_the_sentence():
    assert gas.parse(PAGE) == {"Sabine Pass": 9, "Cameron": 4, "Corpus Christi": 6, "Freeport": 4, "Calcasieu Pass": 3, "Cove Point": 1, "Elba Island": 0,
                               "Plaquemines": 7, "Golden Pass": 1}
    assert gas.parse("<li>Two vessels left U.S. ports.</li><li>Two vessels left from Sabine Pass.</li>")["Sabine Pass"] == 2


@pytest.mark.parametrize("page", ["", PAGE.replace("Nine", "Eight"), "<li>31 LNG vessels left U.S. ports, down 6.</li><li>Five terminals reported fewer.</li>"])
def test_refuses_what_does_not_add_up(page):
    with pytest.raises(ValueError):
        gas.parse(page)


def test_judge():
    o = {date(2027, 1, 6) + timedelta(days=7 * i): 28 for i in range(8)}
    assert gas.judge(o, o)[0] is True and gas.judge({w: 27 for w in o}, o)[0] is True
    assert gas.judge({w: 24 for w in o}, o)[0] is False and gas.judge({}, o)[0] is False
    assert gas.judge({w: 28 + (5 if i % 2 else -5) for i, w in enumerate(o)}, o)[0] is False       # right in total, wrong every week
    assert gas.judge(o, dict(list(o.items())[:7]))[0] is None


def _db(tmp_path, go):
    async def main():
        db = Database(str(tmp_path / "x.sqlite"))
        await db.connect()
        try:
            await go(db)
        finally:
            await db.close()
    asyncio.run(main())


def test_visits(tmp_path):
    lat, lon = gas.PIERS["Freeport"]

    async def go(db):
        async def hear(ship, hours, knots=0.0, off=0.0):
            for h in hours:                                    # stored every hour, like a feed that is flushed in between
                w.add(ship, lat + off, lon, knots, T + timedelta(hours=h))
                await w.store(db)
        w = gas.PierWatch()
        for ship in (1, 3, 4, 5):
            w.size(ship, 295, 46)
        w.size(2, 250, 44)                                     # an oil tanker
        for ship, args in {1: (range(20),), 2: (range(20),), 3: (range(5),), 4: (range(20), 6.0), 5: (range(20), 0.0, 0.018)}.items():
            await hear(ship, *args)                            # 3 too short, 4 never still, 5 at the propane pier 2 km away
        await hear(1, range(60, 80))                           # silent for 41 hours: the same visit
        await hear(1, range(200, 220))                         # a new one
        rows = await (await db.conn.execute("SELECT ship, first, last FROM gas_visits ORDER BY ship, first")).fetchall()
        assert [r[0] for r in rows] == [1, 1, 3, 4] and rows[0][2] == gas._iso(T + timedelta(hours=79))
        await db.conn.executescript("CREATE TABLE IF NOT EXISTS ships_heard (hour TEXT, place TEXT, ships INTEGER, PRIMARY KEY(hour, place));")
        await db.conn.execute("INSERT INTO ships_heard VALUES (?,?,?)", (gas._iso(T - timedelta(days=20)), "US Gulf coast", 9))
        asked = []

        async def eia(have, since):
            asked.append((have, since))
            return {date(2027, 3, 3) + timedelta(days=7 * i): 1 for i in range(2)}
        sound, why = await gas.check(db, T + timedelta(days=12), eia)
        assert sound is None and "2 of 8" in why and asked == [(set(), date(2027, 2, 17))]
        await gas.check(db, T + timedelta(days=12), eia)
        assert asked[1][0] == {date(2027, 3, 3), date(2027, 3, 10)}                                  # known weeks are not asked for again
    _db(tmp_path, go)


def test_the_stream_feeds_it():
    """Gas carriers never reach the app's own tables, but the pier watch must see them."""
    async def go():
        c, (lat, lon) = AISStreamConnector(), gas.PIERS["Cameron"]
        meta = {"MMSI": 311000001, "ShipName": "GAS", "latitude": lat, "longitude": lon, "time_utc": "2027-03-01 12:00:00 +0000 UTC"}
        static = {"Type": 80, "Dimension": {"A": 250, "B": 45, "C": 23, "D": 23}, "MaximumStaticDraught": 11.4, "Name": "GAS"}
        await c.handle({"MessageType": "ShipStaticData", "MetaData": meta, "Message": {"ShipStaticData": static}})
        out = await c.handle({"MessageType": "PositionReport", "MetaData": meta, "Message": {"PositionReport": {"Sog": 0.0, "NavigationalStatus": 5}}})
        assert out == [] and list(c.piers._new) == [("Cameron", 311000001)]
    asyncio.run(go())
