"""Tests for analytics.regions, analytics.cargo and analytics.fleet (offline, temp-dir database)."""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="tw-test-")
os.environ.setdefault("TW_APP__DATA_DIR", _TMP)

import pytest  # noqa: E402

from tankerwatch.analytics import cargo, fleet, regions  # noqa: E402
from tankerwatch.bus import bus  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import CargoEstimate, Position, VesselClass, VesselStatic  # noqa: E402

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def tmpdb(tmp_path: Path):
    db = Database(tmp_path / "test.sqlite")
    run(db.connect())
    yield db
    run(db.close())


def vlcc(mmsi: int = 1) -> VesselStatic:
    return VesselStatic(mmsi=mmsi, name="BIG CRUDE", vessel_class=VesselClass.VLCC, length_m=333, beam_m=60,
                        design_draught_m=22.0, dwt_t=300_000)


def pos(mmsi: int, lat: float, lon: float, sog: float = 0.0, draught: float | None = None,
        ts: datetime = NOW) -> Position:
    return Position(mmsi=mmsi, ts=ts, lat=lat, lon=lon, sog_kn=sog, cog_deg=90.0, draught_m=draught, source="test")


# ----------------------------------------------------------------------------- regions
class TestRegions:
    def test_known_points(self):
        assert regions.region_of(26.64, 50.16) == "Persian Gulf"      # Ras Tanura
        assert regions.region_of(29.55, -94.95) == "US Gulf"          # Houston
        assert regions.region_of(0.0, -150.0) == "Pacific"            # mid-Pacific
        assert regions.region_of(20.0, 165.0) == "Pacific"            # west of the dateline
        assert regions.region_of(51.95, 4.1) == "North Sea"           # Rotterdam
        assert regions.region_of(1.25, 103.85) == "Singapore/Malacca"
        assert regions.region_of(44.7, 37.8) == "Black Sea"           # Novorossiysk, not Med
        assert regions.region_of(15.0, -100.0) == "Pacific"           # off Mexico's Pacific coast
        assert regions.region_of(-70.0, 0.0) is None                  # Antarctic

    def test_every_region_contains_its_centroid_or_is_valid(self):
        for name, poly in regions.REGIONS.items():
            assert len(poly) >= 3, name
            assert all(-90 <= la <= 90 for la, _ in poly), name

    def test_ports(self):
        assert regions.port_of(26.64, 50.16) == "Ras Tanura"
        assert regions.port_of(29.55, -94.95) == "Houston"
        assert regions.port_of(0.0, -150.0) is None
        assert regions.port_role("Ras Tanura") == "export"
        assert regions.port_role("Ningbo") == "import"
        assert regions.port_role(None) is None
        assert len(regions.PORT_POLYGONS) >= 25
        for name, (la0, lo0, la1, lo1) in regions.PORT_POLYGONS.items():
            assert la0 < la1 and lo0 < lo1, name
            assert regions.port_of((la0 + la1) / 2, (lo0 + lo1) / 2) is not None, name

    def test_export_import_sets_are_regions(self):
        assert regions.EXPORT_REGIONS <= set(regions.REGIONS)
        assert regions.IMPORT_REGIONS <= set(regions.REGIONS)
        assert not (regions.EXPORT_REGIONS & regions.IMPORT_REGIONS)

    def test_point_in_polygon_square(self):
        sq = [(0, 0), (0, 10), (10, 10), (10, 0)]
        assert regions.point_in_polygon(5, 5, sq)
        assert not regions.point_in_polygon(15, 5, sq)
        assert not regions.point_in_polygon(5, -1, sq)


# ----------------------------------------------------------------------------- cargo.estimate
class TestEstimate:
    def test_vlcc_laden_at_21_5m(self):
        e = cargo.estimate(vlcc(), pos(1, 26.0, 52.0, sog=0.0, draught=21.5), draught_age_hours=0.0)
        assert e.method == "draught"
        assert e.state == "laden"
        assert e.laden_fraction > 0.9
        assert 260_000 <= e.cargo_tonnes <= 300_000          # ≈ 290k t
        assert 1.9e6 <= e.cargo_bbl <= 2.2e6                  # ≈ 2.1 Mbbl
        assert e.confidence == pytest.approx(1.0)
        assert abs(e.cargo_bbl / e.cargo_tonnes - 7.33) < 0.01

    def test_vlcc_ballast_at_9m(self):
        e = cargo.estimate(vlcc(), pos(1, 26.0, 52.0, sog=13.5, draught=9.0))
        assert e.state == "ballast"
        assert e.laden_fraction < 0.1
        assert e.cargo_tonnes < 10_000

    def test_partial(self):
        e = cargo.estimate(vlcc(), pos(1, 26.0, 52.0, sog=0.0, draught=15.0))
        assert e.state == "partial"
        assert 0.35 < e.laden_fraction < 0.75

    def test_speed_only(self):
        slow = cargo.estimate(vlcc(), pos(1, 0, 0, sog=11.0))
        fast = cargo.estimate(vlcc(), pos(1, 0, 0, sog=14.0))
        mid = cargo.estimate(vlcc(), pos(1, 0, 0, sog=12.75))
        assert slow.method == fast.method == mid.method == "speed"
        assert slow.laden_fraction > 0.75 and slow.state == "laden"
        assert fast.laden_fraction < 0.35 and fast.state == "ballast"
        assert mid.state == "unknown" and mid.confidence < 0.2
        assert max(slow.confidence, fast.confidence) <= 0.35

    def test_no_information(self):
        e = cargo.estimate(vlcc(), pos(1, 0, 0, sog=0.0))
        assert e.method == "none" and e.state == "unknown" and e.confidence == 0.0

    def test_fused_and_stale_draught(self):
        fresh = cargo.estimate(vlcc(), pos(1, 0, 0, sog=11.5, draught=21.5), draught_age_hours=0.0)
        stale = cargo.estimate(vlcc(), pos(1, 0, 0, sog=13.8, draught=21.5), draught_age_hours=200.0)
        assert fresh.method == "fused" and stale.method == "fused"
        assert fresh.confidence > stale.confidence
        assert stale.confidence <= cargo.STALE_AGE_FLOOR + 0.05   # 0.6 floor at/after stale hours, minus disagreement
        assert stale.confidence >= 0.45                           # ...but a stale draught is still decent evidence
        assert stale.laden_fraction <= fresh.laden_fraction       # fast speed may nudge a stale draught, never flip it
        assert stale.state == "laden" and stale.laden_fraction > 0.9

    def test_class_defaults_when_dims_missing(self):
        unknown = VesselStatic(mmsi=9)                        # nothing known
        e = cargo.estimate(unknown, pos(9, 0, 0, sog=0.0, draught=14.0), draught_age_hours=0.0)
        assert e.method == "draught"
        assert e.confidence <= 0.5                            # dims guessed → low confidence
        inferred = VesselStatic(mmsi=10, length_m=333, beam_m=60)
        d = cargo.resolve_dims(inferred)
        assert d["vessel_class"] == VesselClass.VLCC
        assert d["dwt_t"] == pytest.approx(300_000)

    def test_displacement_formula(self):
        # Δ = Cb·L·B·T·ρ  → VLCC fully laden ≈ 350k t displacement
        d = cargo.displacement_t(330, 60, 22, cb=0.84, rho=1.025)
        assert 330_000 < d < 400_000


# ----------------------------------------------------------------------------- CargoEngine
class TestEngine:
    def test_engine_rate_limit_and_publish(self, tmpdb):
        async def go():
            engine = cargo.CargoEngine(db=tmpdb, min_interval=timedelta(minutes=10))
            got: list[CargoEstimate] = []
            unsub = bus.subscribe("cargo", lambda t, d: got.append(d))
            try:
                await engine.on_static("static", vlcc(1))
                t0 = NOW
                e1 = await engine.on_position("position", pos(1, 26, 52, sog=0, draught=21.5, ts=t0))
                e2 = await engine.on_position("position", pos(1, 26, 52, sog=0, draught=21.5, ts=t0 + timedelta(minutes=3)))
                e3 = await engine.on_position("position", pos(1, 26, 52, sog=0, draught=None, ts=t0 + timedelta(minutes=12)))
                assert e1.state == e2.state == e3.state == "laden"
                assert e3.draught_m == 21.5                                   # remembered draught
                assert e3.confidence < e1.confidence                           # and it aged
                assert engine.stored == 2 and len(got) == 2                    # e2 was rate-limited
                # state flip stores immediately even within the interval
                e4 = await engine.on_position("position", pos(1, 26, 52, sog=0, draught=9.0, ts=t0 + timedelta(minutes=13)))
                assert e4.state == "ballast" and engine.stored == 3
                assert engine.pending == 3                                     # batched, not yet written
                assert await engine.flush() == 3 and engine.pending == 0
                hist = await tmpdb.cargo_history(1)
                assert len(hist) == 3
            finally:
                unsub()
        run(go())

    def test_engine_stores_hourly_and_every_draught_change(self, tmpdb):
        async def go():
            engine = cargo.CargoEngine(db=tmpdb)
            await engine.on_static("static", vlcc(1))
            for minute, draught in ((0, 21.5), (30, 21.5), (31, 20.8), (60, 20.8), (91, 20.8)):
                await engine.on_position("position", pos(1, 26, 52, sog=0, draught=draught, ts=NOW + timedelta(minutes=minute)))
            await engine.flush()
            return [(int((c.ts - NOW).total_seconds() // 60), c.draught_m) for c in await tmpdb.cargo_history(1)]

        rows = run(go())
        assert rows == [(0, 21.5), (31, 20.8), (91, 20.8)]

    def test_replayed_positions_are_published_but_never_stored(self, tmpdb, monkeypatch):
        """Donald (PR #20 thread, 06:47 UTC): a replay re-publishes stored positions and the engine estimated and
        stored ~4,940 cargo rows per run, changing the history the next run read. A position marked by the replay
        engine (``replay.mark_replayed``) is estimated and published (the map follows the replay) but never
        queued for the database; the live draught memory does not learn from it; the marker survives
        ``model_copy``; without a marker the clock rule applies (stamped at/before the running replay's clock)."""
        from tankerwatch import replay

        async def go():
            engine = cargo.CargoEngine(db=tmpdb, min_interval=timedelta(minutes=10))
            got: list[CargoEstimate] = []
            unsub = bus.subscribe("cargo", lambda t, d: got.append(d))
            try:
                await engine.on_static("static", vlcc(1))
                t0 = NOW - timedelta(days=30)                                  # the replayed past
                # live memory first: a real report at NOW with draught 9.0 (ballast)
                live = await engine.on_position("position", pos(1, 26, 52, sog=0, draught=9.0, ts=NOW))
                assert live.state == "ballast" and engine.stored == 1 and len(got) == 1
                # the replay re-publishes history: laden at 21.5 m thirty days ago, four reports in 15 minutes
                ests = []
                for m in (0, 3, 12, 13):
                    p = replay.mark_replayed(pos(1, 26, 52, sog=0, draught=21.5, ts=t0 + timedelta(minutes=m)))
                    assert replay.is_replayed(p) and not replay.is_replayed(pos(1, 26, 52, ts=t0))
                    ests.append(await engine.on_position("position", p))
                assert all(e is not None and e.state == "laden" for e in ests)
                assert engine.replayed == 4 and engine.computed == 5
                assert engine.stored == 1 and engine.pending == 1                # nothing new queued for the DB
                assert engine.replayed_published == 2 and len(got) == 3          # rate-limited like a live one (0, 12 min)
                assert engine.latest(1).state == "laden"                         # the screens follow the replay
                assert engine._draught[1][0] == 9.0                              # live memory untouched
                # a replayed report without a draught falls back to the REPLAY's memory, not the live one
                e = await engine.on_position("position", replay.mark_replayed(pos(1, 26, 52, sog=0, draught=None,
                                                                                  ts=t0 + timedelta(minutes=30))))
                assert e.draught_m == 21.5 and e.state == "laden"
                assert await engine.flush() == 1                                 # only the live row reaches SQLite
                hist = await tmpdb.cargo_history(1)
                assert [h.draught_m for h in hist] == [9.0]
                # the marker survives a copy (the engine copies when it fills in a remembered draught)
                assert replay.is_replayed(replay.mark_replayed(pos(2, 0, 0)).model_copy(update={"sog_kn": 1.0}))
                # clock rule: no marker, but a running replay whose clock is later than the report
                clock = t0 + timedelta(hours=1)
                monkeypatch.setattr(replay, "active", lambda: type("S", (), {"clock": clock})())
                assert replay.is_replayed(pos(3, 0, 0, ts=t0)) and not replay.is_replayed(pos(3, 0, 0, ts=NOW))
                assert replay.is_replayed(pos(3, 0, 0, ts=t0.replace(tzinfo=None)))   # naive stamps read as UTC
                before = engine.stored
                await engine.on_position("position", pos(3, 26, 52, sog=0, draught=21.5, ts=t0))
                assert engine.stored == before and engine.replayed == 6
                monkeypatch.setattr(replay, "active", lambda: None)
                assert not replay.is_replayed(pos(3, 0, 0, ts=t0))
            finally:
                unsub()
        run(go())

    def test_engine_falls_back_to_db_static(self, tmpdb):
        async def go():
            await tmpdb.upsert_vessel(vlcc(5))
            engine = cargo.CargoEngine(db=tmpdb)
            e = await engine.on_position("position", pos(5, 26, 52, sog=0, draught=21.5))
            assert e is not None and e.cargo_tonnes > 250_000
            await engine.flush()
            s = await cargo.summary(tmpdb)
            assert s["laden_vessels"] == 1 and s["total_laden_bbl"] > 1.9e6
            assert "VLCC" in s["by_class"]
        run(go())


# ----------------------------------------------------------------------------- fleet
def _seed(db: Database) -> None:
    """Synthetic world: laden VLCC in the Gulf, ballast Aframax in US Gulf, a 10-day floating
    VLCC in the Indian Ocean, a loading at Ras Tanura and a discharge at Ningbo."""
    async def go():
        now = datetime.now(timezone.utc)
        statics = [vlcc(1), VesselStatic(mmsi=2, vessel_class=VesselClass.AFRAMAX, design_draught_m=14.5, dwt_t=110_000),
                   vlcc(3), vlcc(4), vlcc(5)]
        for s in statics:
            await db.upsert_vessel(s)
        positions, estimates = [], []
        # 1: laden VLCC underway in the Persian Gulf
        positions.append(pos(1, 26.0, 52.0, sog=12.0, draught=21.5, ts=now))
        estimates.append(cargo.estimate(statics[0], positions[-1], 0.0))
        # 2: ballast Aframax in US Gulf
        positions.append(pos(2, 27.0, -92.0, sog=13.5, draught=6.5, ts=now))
        estimates.append(cargo.estimate(statics[1], positions[-1], 0.0))
        # 3: floating storage: still for 10 days in the Indian Ocean, laden
        for d in range(10, -1, -1):
            positions.append(pos(3, 5.0, 75.0, sog=0.2, draught=21.0, ts=now - timedelta(days=d)))
        estimates.append(cargo.estimate(statics[2], positions[-1], 24.0 * 10))
        # 4: loading at Ras Tanura: draught 9 → 21 in the last 24h
        positions.append(pos(4, 26.64, 50.16, sog=0.0, draught=21.0, ts=now))
        estimates.append(cargo.estimate(statics[3], pos(4, 26.64, 50.16, sog=0.0, draught=9.0, ts=now - timedelta(hours=20)), 0.0))
        estimates.append(cargo.estimate(statics[3], positions[-1], 0.0))
        # 5: discharge at Ningbo: 21 → 9
        positions.append(pos(5, 29.95, 122.0, sog=0.0, draught=9.0, ts=now))
        estimates.append(cargo.estimate(statics[4], pos(5, 29.95, 122.0, sog=0.0, draught=21.0, ts=now - timedelta(hours=18)), 0.0))
        estimates.append(cargo.estimate(statics[4], positions[-1], 0.0))
        await db.add_positions(positions)
        await db.add_cargo(estimates)
    run(go())


class TestFleet:
    def test_region_stats(self, tmpdb):
        _seed(tmpdb)
        rows = run(fleet.compute_region_stats(tmpdb))
        by = {r.region: r for r in rows}
        assert set(regions.REGIONS) <= set(by) and fleet.GLOBAL in by

        pg = by["Persian Gulf"]
        assert pg.vessels == 2 and pg.laden_vessels == 2
        assert pg.laden_bbl > 3.5e6
        assert pg.avg_laden_speed_kn == pytest.approx(12.0)
        assert pg.loadings_bbl_per_day > 1.5e6                 # 9 → 21 m at Ras Tanura
        assert pg.discharges_bbl_per_day == 0

        usg = by["US Gulf"]
        assert usg.vessels == 1 and usg.laden_vessels == 0 and usg.laden_bbl == 0

        io = by["Indian Ocean"]
        assert io.vessels == 1 and io.floating_storage_bbl > 1.9e6

        ea = by["East Asia"]
        assert ea.discharges_bbl_per_day > 1.5e6 and ea.loadings_bbl_per_day == 0

        g = by[fleet.GLOBAL]
        assert g.vessels == 5 and g.laden_vessels == 3
        assert g.floating_storage_bbl == io.floating_storage_bbl
        assert g.loadings_bbl_per_day == pg.loadings_bbl_per_day

        # stored + memoised floating-storage marker
        stored = run(tmpdb.region_stats(fleet.GLOBAL))
        assert stored and stored[-1].vessels == 5
        assert run(tmpdb.get_kv("floating:3")) is not None
        assert run(tmpdb.get_kv("floating:1")) is None

    def test_floating_marker_cleared_when_vessel_moves(self, tmpdb):
        _seed(tmpdb)
        run(fleet.compute_region_stats(tmpdb))
        assert run(tmpdb.get_kv("floating:3")) is not None
        run(tmpdb.add_positions([pos(3, 5.5, 75.5, sog=11.0, draught=21.0, ts=datetime.now(timezone.utc))]))
        rows = run(fleet.compute_region_stats(tmpdb))
        assert run(tmpdb.get_kv("floating:3")) is None
        assert {r.region: r for r in rows}["Indian Ocean"].floating_storage_bbl == 0

    def test_fleet_summary(self, tmpdb):
        _seed(tmpdb)
        s = run(fleet.fleet_summary(tmpdb))            # computes on demand when nothing stored
        assert s["vessels"] == 5 and s["laden_vessels"] == 3
        assert s["floating_storage_bbl"] > 1.9e6
        assert s["busiest_region"] == "Persian Gulf"
        assert any(r["region"] == "Persian Gulf" and r["is_export"] for r in s["regions"])
        assert s["net_flow_bbl_per_day"] == pytest.approx(s["loadings_bbl_per_day"] - s["discharges_bbl_per_day"])

    def test_empty_db(self, tmpdb):
        rows = run(fleet.compute_region_stats(tmpdb))
        assert all(r.vessels == 0 for r in rows)
        s = run(fleet.fleet_summary(tmpdb))
        assert s["vessels"] == 0 and s["laden_bbl"] == 0

    def test_stationary_since(self):
        t = [pos(1, 0, 0, sog=10, ts=NOW - timedelta(hours=3)), pos(1, 0, 0, sog=0.3, ts=NOW - timedelta(hours=2)),
             pos(1, 0, 0, sog=0.1, ts=NOW)]
        assert fleet.stationary_since(t) == NOW - timedelta(hours=2)
        assert fleet.stationary_since(t[:1]) is None
        assert fleet.classify_event(+5.0, 26.64, 50.16, "Persian Gulf") == "loading"
        assert fleet.classify_event(-5.0, 29.95, 122.0, "East Asia") == "discharge"
        assert fleet.classify_event(-5.0, 26.64, 50.16, "Persian Gulf") is None   # discharge at export port
        assert fleet.classify_event(+0.1, 26.64, 50.16, "Persian Gulf") is None   # noise


def test_buffered_live_estimates_are_stored_as_history_even_once_a_replay_runs(tmp_path, monkeypatch):
    """Donald's finding 16: a flush that happens after a replay took the clock still writes history rows."""
    import asyncio
    from datetime import datetime, timezone
    from tankerwatch import replay
    from tankerwatch.analytics import cargo as cargo_mod
    from tankerwatch.db import Database
    from tankerwatch.models import CargoEstimate

    async def go():
        db = await Database(tmp_path / "c.sqlite").connect()
        try:
            engine = cargo_mod.CargoEngine(db)
            engine._pending.append(CargoEstimate(mmsi=1, ts=datetime(2026, 12, 20, tzinfo=timezone.utc), draught_m=10.0,
                                                 laden_fraction=0.5, cargo_tonnes=1.0, cargo_bbl=7.0, method="draught",
                                                 confidence=0.5, state="laden"))
            monkeypatch.setattr(replay, "current_id", lambda: "rp-live")
            monkeypatch.setattr(cargo_mod, "_replay_current_id", lambda: "rp-live", raising=False)
            import tankerwatch.db as dbm
            monkeypatch.setattr(dbm, "_active_replay_id", lambda: "rp-live")
            assert await engine.flush() == 1
            cur = await db.conn.execute("SELECT replay_id FROM cargo")
            return [r[0] for r in await cur.fetchall()]
        finally:
            await db.close()
    assert asyncio.run(go()) == [None]
