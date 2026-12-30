"""Gas (LNG) carriers send the same AIS type as oil tankers. They must never count as oil."""
import asyncio

import pytest

from tankerwatch.ingest.aishub import parse_aishub_record
from tankerwatch.ingest.aisstream import AISStreamConnector
from tankerwatch.ingest.vessel_specs import oil_type


@pytest.mark.parametrize("length,beam,draught,oil", [
    (295, 46, 9.4, False), (299, 48, 11.8, False), (285, 43, 12.5, False), (277, 43, 12.0, False),      # LNG carriers seen at US terminals
    (315, 50, 12.0, False), (345, 54, 12.0, False), (295, 46, None, False),                              # the two biggest kinds; draught not sent
    (333, 60, 20.5, True), (333, 60, 9.5, True), (274, 48, 8.0, True), (250, 44, 7.2, True),             # VLCC, Suezmax, Aframax, full or empty
    (287, 50, 18.8, True), (269, 43, 17.3, True),                                                        # oil tankers with the same shape, loaded
    (None, None, None, True), (0, 0, 9.0, True),                                                         # size unknown: keep it
])
def test_shape(length, beam, draught, oil):
    assert oil_type(80, length, beam, draught) == (80 if oil else 0)


def test_other_ships_stay_what_they_are():
    assert oil_type(70, 295, 46, 12.0) == 70 and oil_type(None, 295, 46, 12.0) is None


def static(mmsi, length, beam, draught):
    return {"MessageType": "ShipStaticData", "MetaData": {"MMSI": mmsi, "ShipName": "X", "time_utc": "2026-12-30 12:00:00 +0000 UTC"},
            "Message": {"ShipStaticData": {"UserID": mmsi, "Type": 80, "MaximumStaticDraught": draught,
                                           "Dimension": {"A": length - 40, "B": 40, "C": beam / 2, "D": beam / 2}}}}


def position(mmsi):
    return {"MessageType": "PositionReport", "MetaData": {"MMSI": mmsi, "latitude": 29.0, "longitude": -93.5, "time_utc": "2026-12-30 12:00:00 +0000 UTC"},
            "Message": {"PositionReport": {"UserID": mmsi, "Latitude": 29.0, "Longitude": -93.5, "Sog": 12.0, "Cog": 180.0}}}


def test_the_live_feed_lets_oil_through_and_gas_not():
    async def go():
        feed = AISStreamConnector()
        for mmsi, size in ((1001, (295, 46, 11.5)), (1002, (274, 48, 16.0))):
            await feed.handle(position(mmsi), persist=False)
            await feed.handle(static(mmsi, *size), persist=False)
        assert await feed.handle(position(1001), persist=False) == []
        assert [topic for topic, _ in await feed.handle(position(1002), persist=False)] == ["position"]
    asyncio.run(go())


def test_aishub_too():
    row = {"MMSI": 1, "LATITUDE": 29.0, "LONGITUDE": -93.5, "TYPE": 80, "A": 255, "B": 40, "C": 23, "D": 23, "DRAUGHT": 11.5, "TIME": "2026-12-30 12:00:00 GMT"}
    assert parse_aishub_record(row)[1].ship_type == 0
    assert parse_aishub_record({**row, "D": 37})[1].ship_type == 80
