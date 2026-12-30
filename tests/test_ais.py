"""Tests for the AIS ingest modules: vessel_specs, aisstream, aishub, datalastic (no network)."""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone

_TMP = tempfile.mkdtemp(prefix="tw-test-ais-")
os.environ.setdefault("TW_APP__DATA_DIR", _TMP)
os.environ.setdefault("TW_CONFIG", os.path.join(_TMP, "config.yaml"))

import pytest  # noqa: E402

from tankerwatch import db as dbmod  # noqa: E402
from tankerwatch.bus import bus  # noqa: E402
from tankerwatch.config import settings  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.ingest import aishub, aisstream, datalastic, vessel_specs  # noqa: E402
from tankerwatch.ingest.aishub import AISHubConnector, parse_aishub_eta, parse_aishub_record, parse_aishub_response  # noqa: E402
from tankerwatch.ingest.aisstream import (AISStreamConnector, TankerGate, bounding_boxes_from_config,  # noqa: E402
                                          parse_aisstream_time, parse_eta, parse_position_report, parse_ship_static)
from tankerwatch.ingest.datalastic import (BudgetExhausted, DailyBudget, DatalasticConnector,  # noqa: E402
                                           positions_from_history, static_from_vessel_pro)
from tankerwatch.ingest.vessel_specs import (CLASS_TABLE, ballast_draught, enrich, infer_class, is_tanker,  # noqa: E402
                                             tanker_cargo_hint)
from tankerwatch.models import Position, VesselClass, VesselStatic  # noqa: E402


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """A fresh Database in a temp dir, installed as the process-wide `get_db()` instance."""
    database = Database(tmp_path / "test.sqlite")

    async def _connect():
        await database.connect()
        monkeypatch.setattr(dbmod, "_db", database)

    run(_connect())
    yield database
    run(database.close())
    monkeypatch.setattr(dbmod, "_db", None)


@pytest.fixture
def captured():
    """Collect everything published on the bus during a test."""
    events: list[tuple[str, object]] = []
    unsubs = [bus.subscribe(t, lambda topic, data: events.append((topic, data))) for t in ("position", "static")]
    yield events
    for u in unsubs:
        u()


# ======================================================================================
# vessel_specs
# ======================================================================================
class TestVesselSpecs:
    def test_class_table_shape(self):
        for cls, row in CLASS_TABLE.items():
            assert cls != VesselClass.UNKNOWN
            for k in ("length_m", "beam_m", "design_draught_m", "dwt_t", "cb", "ballast_draught_ratio"):
                assert row[k] > 0, (cls, k)
            assert 0.78 <= row["cb"] <= 0.88
        assert CLASS_TABLE[VesselClass.VLCC]["dwt_t"] == 300_000

    @pytest.mark.parametrize("code,expected", [(80, True), (84, True), (89, True), (79, False), (90, False),
                                               (70, False), (None, False), ("81", True), ("x", False)])
    def test_is_tanker(self, code, expected):
        assert is_tanker(code) is expected

    @pytest.mark.parametrize("dwt,expected", [
        (320_000, VesselClass.VLCC), (200_000, VesselClass.VLCC), (199_999, VesselClass.SUEZMAX),
        (125_000, VesselClass.SUEZMAX), (124_999, VesselClass.AFRAMAX), (80_000, VesselClass.AFRAMAX),
        (79_999, VesselClass.PANAMAX), (60_000, VesselClass.PANAMAX), (59_999, VesselClass.MR),
        (40_000, VesselClass.MR), (39_999, VesselClass.HANDY), (10_000, VesselClass.HANDY),
        (9_999, VesselClass.UNKNOWN), (600_000, VesselClass.VLCC),
    ])
    def test_infer_class_dwt_boundaries(self, dwt, expected):
        # DWT wins even when dimensions disagree
        assert infer_class(100.0, 20.0, dwt) == expected

    @pytest.mark.parametrize("length,beam,expected", [
        (333, 60, VesselClass.VLCC), (300, 52, VesselClass.VLCC), (299.9, 52, VesselClass.SUEZMAX),
        (274, 48, VesselClass.SUEZMAX), (260, 44, VesselClass.SUEZMAX), (259, 44, VesselClass.AFRAMAX),
        (245, 42, VesselClass.AFRAMAX), (225, 38, VesselClass.AFRAMAX), (224, 38, VesselClass.PANAMAX),
        (228, 32, VesselClass.PANAMAX), (200, 32, VesselClass.PANAMAX), (199, 32, VesselClass.MR),
        (183, 32, VesselClass.MR), (165, 27, VesselClass.MR), (164, 27, VesselClass.HANDY),
        (150, 27, VesselClass.HANDY), (100, 16, VesselClass.HANDY), (99, 16, VesselClass.UNKNOWN),
        (59, 10, VesselClass.UNKNOWN), (None, None, VesselClass.UNKNOWN), (0, 0, VesselClass.UNKNOWN),
    ])
    def test_infer_class_lxb_bands(self, length, beam, expected):
        assert infer_class(length, beam) == expected

    def test_infer_class_beam_tiebreak(self):
        # Long but narrow hull (e.g. 310 m x 40 m) is not a VLCC; falls to the first band whose beam fits.
        assert infer_class(310, 40) == VesselClass.AFRAMAX
        # Unknown beam -> length alone decides
        assert infer_class(310, None) == VesselClass.VLCC

    def test_enrich_fills_from_dims(self):
        s = VesselStatic(mmsi=1, name="T", ship_type=80, length_m=333.0, beam_m=60.0)
        e = enrich(s)
        assert e is not s and s.dwt_t is None  # input untouched
        assert e.vessel_class == VesselClass.VLCC
        assert e.dwt_t == 300_000 and e.design_draught_m == 22.0
        assert e.length_m == 333.0 and e.beam_m == 60.0  # observed dims preserved

    def test_enrich_uses_dwt_first_and_estimates_from_full_dims(self):
        s = VesselStatic(mmsi=2, ship_type=80, dwt_t=150_000)
        e = enrich(s)
        assert e.vessel_class == VesselClass.SUEZMAX
        assert (e.length_m, e.beam_m, e.design_draught_m) == (274.0, 48.0, 17.0)
        # Full observed dims but no DWT -> DWT estimated from envelope, clamped to class band
        s2 = VesselStatic(mmsi=3, ship_type=80, length_m=250, beam_m=44, design_draught_m=15)
        e2 = enrich(s2)
        assert e2.vessel_class == VesselClass.AFRAMAX
        assert 80_000 <= e2.dwt_t < 125_000

    def test_enrich_unknown_stays_unknown(self):
        s = VesselStatic(mmsi=4, ship_type=80)
        e = enrich(s)
        assert e.vessel_class == VesselClass.UNKNOWN and e.dwt_t is None and e.length_m is None
        assert e.updated_at == s.updated_at

    def test_enrich_respects_explicit_class(self):
        s = VesselStatic(mmsi=5, vessel_class=VesselClass.LR2, length_m=245, beam_m=42)
        e = enrich(s)
        assert e.vessel_class == VesselClass.LR2 and e.dwt_t == 110_000

    def test_cargo_hint_and_ballast(self):
        assert tanker_cargo_hint(81) == "crude"
        assert tanker_cargo_hint(83) == "product"
        assert tanker_cargo_hint(80, dwt_t=300_000) == "crude"
        assert tanker_cargo_hint(80, dwt_t=45_000) == "product"
        assert tanker_cargo_hint(80, VesselClass.MR) == "product"
        assert tanker_cargo_hint(70) == "unknown"
        assert ballast_draught(VesselClass.VLCC) == pytest.approx(22 * 0.42, abs=0.01)
        assert ballast_draught(VesselClass.UNKNOWN) is None


# ======================================================================================
# aisstream
# ======================================================================================
POS_MSG = {
    "MessageType": "PositionReport",
    "MetaData": {"MMSI": 538005123, "ShipName": "NEW VANGUARD   ", "latitude": 25.123, "longitude": 55.456,
                 "time_utc": "2024-01-01 12:00:00.123456789 +0000 UTC"},
    "Message": {"PositionReport": {"Sog": 12.3, "Cog": 271.5, "TrueHeading": 270, "NavigationalStatus": 0}},
}
STATIC_MSG = {
    "MessageType": "ShipStaticData",
    "MetaData": {"MMSI": 538005123, "ShipName": "NEW VANGUARD", "latitude": 25.1, "longitude": 55.4,
                 "time_utc": "2024-01-01 12:00:05.5 +0000 UTC"},
    "Message": {"ShipStaticData": {"ImoNumber": 9876543, "Type": 80,
                                   "Dimension": {"A": 280, "B": 53, "C": 30, "D": 30},
                                   "MaximumStaticDraught": 20.5, "Destination": "RAS TANURA@@",
                                   "Eta": {"Month": 1, "Day": 15, "Hour": 12, "Minute": 30}, "Name": "NEW VANGUARD"}},
}


def _cargo_ship_static(mmsi: int) -> dict:
    return {"MessageType": "ShipStaticData", "MetaData": {"MMSI": mmsi, "time_utc": "2024-01-01 12:00:00 +0000 UTC"},
            "Message": {"ShipStaticData": {"Type": 70, "Dimension": {"A": 100, "B": 100, "C": 15, "D": 15},
                                           "MaximumStaticDraught": 9.0, "Name": "BOXBOAT"}}}


def _pos_msg(mmsi: int, **over) -> dict:
    m = {"MessageType": "PositionReport", "MetaData": {**POS_MSG["MetaData"], "MMSI": mmsi},
         "Message": {"PositionReport": {**POS_MSG["Message"]["PositionReport"], **over}}}
    return m


class TestAISStreamParsing:
    def test_parse_time_formats(self):
        t = parse_aisstream_time("2024-01-01 12:00:00.123456789 +0000 UTC")
        assert t == datetime(2024, 1, 1, 12, 0, 0, 123456, tzinfo=timezone.utc)
        assert parse_aisstream_time("2024-01-01 12:00:00 +0000 UTC") == datetime(2024, 1, 1, 12, tzinfo=timezone.utc)
        assert parse_aisstream_time("2024-01-01T12:00:00Z") == datetime(2024, 1, 1, 12, tzinfo=timezone.utc)
        assert parse_aisstream_time("2024-01-01 14:00:00 +0200 CEST") == datetime(2024, 1, 1, 12, tzinfo=timezone.utc)
        assert parse_aisstream_time(1704110400) == datetime(2024, 1, 1, 12, tzinfo=timezone.utc)
        assert parse_aisstream_time(1704110400000) == datetime(2024, 1, 1, 12, tzinfo=timezone.utc)
        fallback = datetime(2000, 1, 1, tzinfo=timezone.utc)
        assert parse_aisstream_time("garbage", fallback) == fallback
        assert parse_aisstream_time(None, fallback) == fallback

    def test_parse_position_report(self):
        p = parse_position_report(POS_MSG)
        assert isinstance(p, Position)
        assert p.mmsi == 538005123 and p.lat == 25.123 and p.lon == 55.456
        assert p.sog_kn == 12.3 and p.cog_deg == 271.5 and p.heading_deg == 270 and p.nav_status == 0
        assert p.source == "aisstream" and p.draught_m is None
        assert p.ts.microsecond == 123456

    def test_parse_position_unknown_markers(self):
        p = parse_position_report(_pos_msg(1, TrueHeading=511, Sog=102.3, Cog=360.0, NavigationalStatus=15))
        assert p.heading_deg is None and p.sog_kn == 0.0 and p.cog_deg == 0.0 and p.nav_status == 15
        assert parse_position_report({"MessageType": "PositionReport", "MetaData": {"MMSI": 0}}) is None
        bad = _pos_msg(1); bad["MetaData"]["latitude"] = 91.0
        assert parse_position_report(bad) is None

    def test_parse_ship_static(self):
        s, draught = parse_ship_static(STATIC_MSG)
        assert isinstance(s, VesselStatic)
        assert s.mmsi == 538005123 and s.imo == 9876543 and s.ship_type == 80
        assert s.length_m == 333 and s.beam_m == 60
        assert s.name == "NEW VANGUARD" and s.destination == "RAS TANURA"
        assert s.eta == "01-15 12:30"
        assert draught == 20.5 and s.design_draught_m is None  # current draught is not design draught
        assert parse_eta({"Month": 0, "Day": 0, "Hour": 24, "Minute": 60}) is None
        assert parse_eta({"Month": 3, "Day": 2, "Hour": 24, "Minute": 60}) == "03-02 --:--"

    def test_bounding_boxes(self):
        assert bounding_boxes_from_config("world") == [[[-90.0, -180.0], [90.0, 180.0]]]
        assert bounding_boxes_from_config(None) == [[[-90.0, -180.0], [90.0, 180.0]]]
        boxes = bounding_boxes_from_config([[[30, 48], [20, 60]], "junk", [[95, 0], [0, 0]]])
        assert boxes == [[[20.0, 48.0], [30.0, 60.0]]]
        assert bounding_boxes_from_config(["junk"]) == [[[-90.0, -180.0], [90.0, 180.0]]]

    def test_subscription_message(self, monkeypatch):
        monkeypatch.setitem(settings.data["keys"], "aisstream", "abc123")
        monkeypatch.setitem(settings.data["connectors"]["aisstream"], "bounding_boxes", "world")
        c = AISStreamConnector()
        sub = c.subscription()
        assert sub == {"APIKey": "abc123", "BoundingBoxes": [[[-90.0, -180.0], [90.0, 180.0]]],
                       "FilterMessageTypes": ["PositionReport", "ShipStaticData"]}
        assert c.name == "aisstream" and c.kind == "ais" and c.requires_key and c.key_names == ("aisstream",)
        assert c.monthly_cost_usd == 0 and aisstream.CONNECTOR_CLASS is AISStreamConnector


class TestTankerGate:
    def test_buffer_then_release_on_tanker_static(self):
        g = TankerGate(ttl_seconds=600)
        p1 = parse_position_report(_pos_msg(7))
        assert g.on_position(p1, now=0.0) is None            # unknown type -> buffered
        p2 = parse_position_report(_pos_msg(7, Sog=5.0))
        assert g.on_position(p2, now=1.0) is None            # replaces the buffered one
        s, d = parse_ship_static({**STATIC_MSG, "MetaData": {**STATIC_MSG["MetaData"], "MMSI": 7}})
        released = g.on_static(s, d, now=2.0)
        assert len(released) == 1 and released[0].sog_kn == 5.0 and released[0].draught_m == 20.5
        # now known tanker -> passes straight through with draught attached
        out = g.on_position(parse_position_report(_pos_msg(7)), now=3.0)
        assert out is not None and out.draught_m == 20.5

    def test_non_tanker_dropped(self):
        g = TankerGate()
        g.on_position(parse_position_report(_pos_msg(8)), now=0.0)
        s, d = parse_ship_static(_cargo_ship_static(8))
        assert g.on_static(s, d, now=1.0) == []
        assert g.on_position(parse_position_report(_pos_msg(8)), now=2.0) is None
        assert 8 not in g.pending

    def test_buffer_expires_after_ttl(self):
        g = TankerGate(ttl_seconds=600)
        g.on_position(parse_position_report(_pos_msg(9)), now=0.0)
        assert g.expire(now=599.0) == 0 and 9 in g.pending
        assert g.expire(now=601.0) == 1 and 9 not in g.pending
        # Static arriving late for a stale buffered position releases nothing
        g.on_position(parse_position_report(_pos_msg(10)), now=0.0)
        s, d = parse_ship_static({**STATIC_MSG, "MetaData": {**STATIC_MSG["MetaData"], "MMSI": 10}})
        assert g.on_static(s, d, now=700.0) == []

    def test_pending_cap(self):
        g = TankerGate(max_pending=3)
        for m in range(1, 5):
            g.on_position(parse_position_report(_pos_msg(m)), now=float(m))
        assert len(g.pending) == 3 and 1 not in g.pending and g.dropped == 1


class TestAISStreamConnector:
    def test_handle_messages_publishes_and_persists(self, tmp_db, captured):
        c = AISStreamConnector()

        async def go():
            ev1 = await c.handle(POS_MSG)                 # buffered, nothing published
            assert ev1 == []
            ev2 = await c.handle(STATIC_MSG)              # tanker -> static + released position
            assert [t for t, _ in ev2] == ["static", "position"]
            static = ev2[0][1]
            assert static.vessel_class == VesselClass.VLCC and static.dwt_t == 300_000
            assert ev2[1][1].draught_m == 20.5
            ev3 = await c.handle(_cargo_ship_static(42))  # non-tanker static: ignored entirely
            assert ev3 == []
            ev4 = await c.handle(_pos_msg(42))
            assert ev4 == []
            ev5 = await c.handle_raw(b'{"MessageType":"PositionReport","MetaData":{"MMSI":538005123,"latitude":25.2,'
                                     b'"longitude":55.5,"time_utc":"2024-01-01 12:01:00 +0000 UTC"},'
                                     b'"Message":{"PositionReport":{"Sog":12.0,"Cog":270,"TrueHeading":511}}}')
            assert len(ev5) == 1 and ev5[0][1].heading_deg is None
            assert await c.handle_raw(b"not json") == []
            n = await c.flush()
            assert n == 3  # 1 static + 2 positions
            v = await tmp_db.get_vessel(538005123)
            assert v is not None and v.name == "NEW VANGUARD" and v.vessel_class == VesselClass.VLCC
            track = await tmp_db.track(538005123, hours=24 * 365 * 10)
            assert len(track) == 2 and all(p.draught_m == 20.5 for p in track)
            assert await tmp_db.get_vessel(42) is None

        run(go())
        assert [t for t, _ in captured] == ["static", "position", "position"]
        assert c.status.state == "live" and c.status.messages == 3
        assert c.stats["positions"] == 3 and c.stats["statics"] == 2 and c.stats["tanker_positions"] == 2

    def test_auto_flush_at_row_threshold(self, tmp_db):
        c = AISStreamConnector()
        c.flush_rows = 5

        async def go():
            await c.handle(STATIC_MSG)
            for i in range(5):   # another status each time, so the thinner keeps them all
                await c.handle(_pos_msg(538005123, NavigationalStatus=i))
            # threshold reached inside handle -> batch already written
            assert c._pos_batch == []
            assert len(await tmp_db.track(538005123, hours=24 * 365 * 10)) == 5

        run(go())

    def test_stored_track_is_thinned_but_the_map_gets_every_message(self, tmp_db, captured):
        c = AISStreamConnector()

        async def go():
            await c.handle(STATIC_MSG)
            for i in range(60):                      # an hour under way, one message a minute
                msg = _pos_msg(538005123, Sog=12.0)
                msg["MetaData"]["time_utc"] = f"2024-01-01 12:{i:02d}:00 +0000 UTC"
                await c.handle(msg)
            await c.flush()
            return await tmp_db.track(538005123, hours=24 * 365 * 10)

        track = run(go())
        assert [p.ts.minute for p in track] == [0, 15, 30, 45]
        assert len([1 for t, _ in captured if t == "position"]) == 60

    def test_thinner_keeps_every_change(self):
        t0 = datetime(2024, 1, 1, tzinfo=timezone.utc)
        keep = aisstream.TrackThinner().keep

        def at(minute, sog, draught=20.0, nav=0, mmsi=1):
            return keep(Position(mmsi=mmsi, ts=t0 + timedelta(minutes=minute), lat=0, lon=0, sog_kn=sog, cog_deg=0,
                                 draught_m=draught, nav_status=nav, source="t"))

        assert at(0, 12) and not at(5, 12) and at(6, 0.1)                # stops
        assert not at(10, 0.9) and not at(20, 0.2)                       # only swinging at anchor
        assert at(21, 0.1, draught=11.0) and at(22, 0.1, draught=11.0, nav=1)
        assert not at(60, 0.1, draught=11.0, nav=1) and at(83, 0.1, draught=11.0, nav=1)     # at rest
        assert at(84, 5, draught=11.0, nav=1)                            # sets off
        assert at(0, 12, mmsi=2)                                         # ships do not share a clock

    def test_latest_position_per_ship(self, tmp_db):
        now = datetime.now(timezone.utc)

        async def go():
            await tmp_db.add_positions([
                Position(mmsi=m, ts=now - timedelta(hours=h), lat=lat, lon=0, sog_kn=1, cog_deg=0, source="t")
                for m, h, lat in ((1, 5, 1), (1, 1, 2), (1, 3, 3), (2, 60, 4), (3, 2, 5), (3, 2, 6), (4, -1, 7))])
            return await tmp_db.latest_positions(48), await tmp_db.latest_positions(100)

        two_days, longer = run(go())
        assert sorted((p.mmsi, p.lat) for p in two_days) == [(1, 2), (3, 6)]        # ship 4 is in the future
        assert sorted((p.mmsi, p.lat) for p in longer) == [(1, 2), (2, 4), (3, 6)]

    def test_latest_positions_of_an_empty_table(self, tmp_db):
        assert run(tmp_db.latest_positions()) == []

    def test_every_kind_of_ship_is_counted_per_place_and_hour(self, tmp_db):
        def fix(mmsi, lat, lon):
            m = _pos_msg(mmsi)
            m["MetaData"].update(latitude=lat, longitude=lon, time_utc="2024-01-01 12:10:00 +0000 UTC")
            return m

        async def go():
            for ships in ((1, 2, 2, 3), (4,)):           # the second connector stands for a restart in the same hour
                c = AISStreamConnector()
                for s in ships:
                    await c.handle(fix(s, 26.0, 56.0))
                await c.handle(fix(9, 50.0, 0.0))        # nowhere near a watched place
                await c.flush()
            cur = await tmp_db.conn.execute("SELECT hour, place, ships FROM ships_heard")
            return [tuple(r) for r in await cur.fetchall()], await tmp_db.latest_positions(24 * 3650)

        heard, stored = run(go())
        assert heard == [("2024-01-01T12:00:00+00:00", "Hormuz", 3)] and stored == []

    def test_error_frame_raises(self):
        c = AISStreamConnector()
        with pytest.raises(RuntimeError, match="Api Key"):
            run(c.handle({"error": "Api Key Is Not Valid"}))

    def test_test_without_key(self, monkeypatch):
        monkeypatch.setitem(settings.data["keys"], "aisstream", "")
        ok, detail = run(AISStreamConnector().test())
        assert ok is False and "missing" in detail


# ======================================================================================
# aishub
# ======================================================================================
AISHUB_RECORD = {"MMSI": 244123456, "TIME": "2024-01-01 12:00:00 GMT", "LONGITUDE": 4.123, "LATITUDE": 51.95,
                 "COG": 181.0, "SOG": 11.5, "HEADING": 182, "NAVSTAT": 0, "IMO": 9123456, "NAME": "DUTCH TANKER",
                 "CALLSIGN": "PBXX", "TYPE": 81, "A": 200, "B": 45, "C": 20, "D": 22, "DRAUGHT": 14.2,
                 "DEST": "ROTTERDAM", "ETA": "01-15 12:00"}
AISHUB_RESPONSE = [{"ERROR": False, "USERNAME": "AH_TEST", "FORMAT": "HUMAN", "RECORDS": 2},
                   [AISHUB_RECORD, {**AISHUB_RECORD, "MMSI": 244999999, "TYPE": 70, "NAME": "BOXBOAT"}]]


class TestAISHub:
    def test_parse_record_human_readable(self):
        pos, static, draught = parse_aishub_record(AISHUB_RECORD)
        assert pos.mmsi == 244123456 and pos.lat == 51.95 and pos.lon == 4.123
        assert pos.sog_kn == 11.5 and pos.cog_deg == 181.0 and pos.heading_deg == 182 and pos.nav_status == 0
        assert pos.ts == datetime(2024, 1, 1, 12, tzinfo=timezone.utc) and pos.source == "aishub"
        assert static.imo == 9123456 and static.name == "DUTCH TANKER" and static.ship_type == 81
        assert static.length_m == 245 and static.beam_m == 42 and static.destination == "ROTTERDAM"
        assert static.eta == "01-15 12:00" and draught == 14.2

    def test_parse_record_raw_encoding(self):
        raw = {**AISHUB_RECORD, "SOG": 115, "COG": 1810, "DRAUGHT": 142, "HEADING": 511, "ETA": (1 << 16) | (15 << 11) | (12 << 6)}
        pos, static, draught = parse_aishub_record(raw)
        assert pos.sog_kn == 11.5 and pos.cog_deg == 181.0 and pos.heading_deg is None
        assert draught == 14.2 and static.eta == "01-15 12:00"
        assert parse_aishub_eta(0) is None and parse_aishub_eta("") is None and parse_aishub_eta("junk") is None

    def test_parse_record_edge_cases(self):
        assert parse_aishub_record({"MMSI": 0}) == (None, None, None)
        pos, static, _ = parse_aishub_record({"MMSI": 5, "LATITUDE": 91, "LONGITUDE": 181, "TYPE": 0})
        assert pos is None and static is not None and static.ship_type is None

    def test_parse_response_shapes(self):
        recs = parse_aishub_response(AISHUB_RESPONSE)
        assert len(recs) == 2
        with pytest.raises(RuntimeError, match="(?i)too frequent"):
            parse_aishub_response([{"ERROR": True, "ERROR_MESSAGE": "Too frequent requests!"}])
        assert parse_aishub_response([AISHUB_RECORD]) == [AISHUB_RECORD]
        assert parse_aishub_response({"RECORDS": [AISHUB_RECORD]}) == [AISHUB_RECORD]
        assert parse_aishub_response("nope") == []

    def test_process_records_filters_and_persists(self, tmp_db, captured):
        c = AISHubConnector()
        assert c.name == "aishub" and c.key_names == ("aishub_username",) and c.requires_key
        assert aishub.CONNECTOR_CLASS is AISHubConnector
        assert c.poll_seconds() >= 60

        async def go():
            events = await c.process_records(parse_aishub_response(AISHUB_RESPONSE))
            topics = [t for t, _ in events]
            assert topics == ["static", "position"]
            static = events[0][1]
            assert static.mmsi == 244123456 and static.vessel_class == VesselClass.AFRAMAX and static.dwt_t == 110_000
            pos = events[1][1]
            assert pos.draught_m == 14.2
            assert await tmp_db.get_vessel(244999999) is None
            assert (await tmp_db.get_vessel(244123456)).name == "DUTCH TANKER"
            # Same record again (same TIME) -> no duplicate position
            events2 = await c.process_records([AISHUB_RECORD])
            assert [t for t, _ in events2] == ["static"]
            # Newer fix -> published
            newer = {**AISHUB_RECORD, "TIME": "2024-01-01 12:01:00 GMT", "SOG": 11.0}
            events3 = await c.process_records([newer])
            assert [t for t, _ in events3] == ["static", "position"] and events3[1][1].sog_kn == 11.0
            assert len(await tmp_db.track(244123456, hours=24 * 365 * 10)) == 2

        run(go())
        assert c.stats["tanker_positions"] == 2 and c.stats["statics"] == 3
        assert c.status.state == "live"

    def test_test_without_key(self, monkeypatch):
        monkeypatch.setitem(settings.data["keys"], "aishub_username", "")
        ok, detail = run(AISHubConnector().test())
        assert ok is False and "aishub_username" in detail


# ======================================================================================
# datalastic
# ======================================================================================
VESSEL_PRO = {"data": {"uuid": "x", "name": "FRONT TANKER", "mmsi": "257123000", "imo": "9456789", "country_iso": "NO",
                       "type": "Tanker", "type_specific": "Crude Oil Tanker", "gross_tonnage": 81000,
                       "deadweight": 156000, "length": 274.2, "breadth": 48.0, "draught_avg": 11.4, "draught_max": 17.1,
                       "year_built": 2012}, "meta": {"duration": 0.1}}
HISTORY = {"data": {"uuid": "x", "name": "FRONT TANKER", "mmsi": "257123000",
                    "positions": [
                        {"lat": 26.0, "lon": 56.0, "speed": 12.1, "course": 100.0, "heading": 101, "navigation_status": 0,
                         "last_position_epoch": 1704110400, "last_position_UTC": "2024-01-01T12:00:00Z"},
                        {"lat": 25.0, "lon": 55.0, "speed": 0.1, "course": 0, "heading": 511, "navigation_status": 1,
                         "last_position_epoch": 1704024000},
                        {"lat": 999, "lon": 0, "last_position_epoch": 1704024000},  # invalid -> skipped
                    ]}}


class TestDatalastic:
    def test_static_from_vessel_pro(self):
        base = VesselStatic(mmsi=257123000, name="FRONT T", ship_type=80, destination="FUJAIRAH")
        s = static_from_vessel_pro(VESSEL_PRO, base=base)
        assert s.mmsi == 257123000 and s.imo == 9456789 and s.name == "FRONT TANKER" and s.flag == "NO"
        assert s.dwt_t == 156000 and s.length_m == 274.2 and s.beam_m == 48.0 and s.design_draught_m == 17.1
        assert s.vessel_class == VesselClass.SUEZMAX and s.ship_type == 80 and s.destination == "FUJAIRAH"
        # type_specific wins over DWT when it names a class
        s2 = static_from_vessel_pro({"data": {"mmsi": 1, "type_specific": "LR2", "deadweight": 109000}})
        assert s2.vessel_class == VesselClass.LR2 and s2.ship_type == 80
        with pytest.raises(ValueError):
            static_from_vessel_pro({"data": {}})

    def test_positions_from_history(self):
        pts = positions_from_history(HISTORY)
        assert len(pts) == 2 and pts[0].ts < pts[1].ts  # oldest first, invalid dropped
        assert pts[1].lat == 26.0 and pts[1].sog_kn == 12.1 and pts[1].heading_deg == 101 and pts[1].source == "datalastic"
        assert pts[0].heading_deg is None and pts[0].nav_status == 1
        assert positions_from_history({"data": {}}) == [] and positions_from_history("x") == []

    def test_daily_budget(self, tmp_db):
        b = DailyBudget(max_per_day=2)

        async def go():
            await b.load(tmp_db)
            assert b.remaining == 2 and b.allow()
            await b.consume(tmp_db)
            await b.consume(tmp_db)
            assert not b.allow() and b.remaining == 0
            b2 = DailyBudget(max_per_day=2)
            await b2.load(tmp_db)       # persisted across instances
            assert b2.used == 2

        run(go())

    def test_connector_defaults_and_budget_guard(self, tmp_db, monkeypatch):
        c = DatalasticConnector()
        assert c.name == "datalastic" and c.key_names == ("datalastic",) and c.monthly_cost_usd == 49.0
        assert datalastic.CONNECTOR_CLASS is DatalasticConnector
        assert c.enabled() is False                     # disabled by default
        assert c.budget.max_per_day == 200
        monkeypatch.setitem(settings.data["keys"], "datalastic", "k")
        c.budget.max_per_day = 0

        async def go():
            with pytest.raises(BudgetExhausted):
                await c.get_vessel_pro(123)
            ok, detail = await c.test()
            assert ok is False and "budget" in detail

        run(go())

    def test_enrich_vessel_with_fake_client(self, tmp_db, captured, monkeypatch):
        monkeypatch.setitem(settings.data["keys"], "datalastic", "k")

        class FakeResp:
            status_code = 200
            def __init__(self, payload): self._p = payload
            def json(self): return self._p
            def raise_for_status(self): pass

        class FakeClient:
            def __init__(self): self.calls = []
            async def get(self, url, params=None, headers=None):
                self.calls.append((url, params))
                if url.endswith("vessel_pro"):
                    return FakeResp(VESSEL_PRO if params["mmsi"] == 257123000 else {"data": {}})
                return FakeResp(HISTORY)

        c = DatalasticConnector()
        client = FakeClient()

        async def go():
            await c.budget.load(tmp_db)
            await tmp_db.upsert_vessel(VesselStatic(mmsi=257123000, name="FRONT T", ship_type=80))
            await tmp_db.upsert_vessel(VesselStatic(mmsi=111, name="NOBODY", ship_type=80))
            await tmp_db.upsert_vessel(VesselStatic(mmsi=222, name="BOX", ship_type=70))
            todo = await c.candidates(tmp_db)
            assert sorted(v.mmsi for v in todo) == [111, 257123000]
            e = await c.enrich_vessel(todo[[v.mmsi for v in todo].index(257123000)], client=client, db=tmp_db)
            assert e.dwt_t == 156000 and e.vessel_class == VesselClass.SUEZMAX
            assert (await tmp_db.get_vessel(257123000)).dwt_t == 156000
            none = await c.enrich_vessel(next(v for v in todo if v.mmsi == 111), client=client, db=tmp_db)
            assert none is None and c.stats["not_found"] == 1
            assert await c.candidates(tmp_db) == []        # both attempted -> not retried today
            n = await c.backfill_history(257123000, days=3, client=client, db=tmp_db)
            assert n == 2 and len(await tmp_db.track(257123000, hours=24 * 365 * 10)) == 2
            assert c.budget.used == 3 and client.calls[0][1]["api-key"] == "k"
            assert client.calls[-1][1]["days"] == 3

        run(go())
        assert [t for t, _ in captured] == ["static", "position", "position"]
        assert c.status.state == "live"
