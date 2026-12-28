"""Tests for tankerwatch.ingest.simulator - deterministic fleet, voyage state machine, draught model, backfill."""
from __future__ import annotations

import asyncio
import collections
import os
import random
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("TW_APP__DATA_DIR", tempfile.mkdtemp(prefix="tw-sim-test-"))

import pytest  # noqa: E402

from tankerwatch.db import Database  # noqa: E402
from tankerwatch.ingest.simulator import (  # noqa: E402
    AIRPORTS, CONNECTOR_CLASS, EDGES, PORTS, SEA_GRAPH, SIM_CLASS_TABLE, STORAGE_SPOTS, WAYPOINTS, PriceModel,
    PRICE_SOURCE_DAILY, PRICE_SOURCE_TICK, SimulatorConnector, VoyageState, haversine_nm, imo_check_digit, is_simulated,
)
from tankerwatch.models import Position, VesselClass, VesselStatic  # noqa: E402


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- static tables / graph


def test_connector_identity():
    c = SimulatorConnector(fleet_size=10, aircraft=2, seed=1)
    assert CONNECTOR_CLASS is SimulatorConnector
    assert c.name == "simulator" and c.kind == "sim" and c.requires_key is False
    assert c.status.name == "simulator" and c.status.key_present is True
    ok, detail = run(c.test())
    assert ok and "10 tankers" in detail


def test_tables_are_consistent():
    assert abs(sum(t["share"] for t in SIM_CLASS_TABLE.values()) - 1.0) < 1e-9
    for a, b in EDGES:
        assert a in WAYPOINTS and b in WAYPOINTS, (a, b)
    for p in PORTS + STORAGE_SPOTS:
        assert p.node in WAYPOINTS, p
    assert {p.name for p in PORTS} >= {"Ras Tanura", "Fujairah", "Basra", "Kharg Island", "Yanbu", "Bonny", "Escravos", "Houston",
                                       "Corpus Christi", "Primorsk", "Novorossiysk", "Sture", "Hound Point", "Jose", "Singapore",
                                       "Ningbo", "Qingdao", "Yeosu", "Chiba", "Jamnagar", "Rotterdam", "Fos", "Trieste", "Augusta", "Sikka"}
    assert len(AIRPORTS) >= 30


def test_every_port_pair_is_routable_and_respects_restrictions():
    for a in PORTS:
        for b in PORTS:
            if a is b:
                continue
            assert SEA_GRAPH.path(a.node, b.node), (a.name, b.name)
    houston = next(p for p in PORTS if p.name == "Houston")
    chiba = next(p for p in PORTS if p.name == "Chiba")
    via_panama = SEA_GRAPH.path(houston.node, chiba.node)
    assert "PANAMA_PAC" in via_panama
    no_panama = SEA_GRAPH.path(houston.node, chiba.node, frozenset({"PANAMA_CARIB", "PANAMA_PAC"}))
    assert no_panama and not ({"PANAMA_CARIB", "PANAMA_PAC"} & set(no_panama))
    # a laden VLCC can use neither Panama nor Suez: US Gulf -> Japan must round the Cape of Good Hope
    laden_vlcc_us = SEA_GRAPH.path(houston.node, chiba.node, frozenset({"PANAMA_CARIB", "PANAMA_PAC", "GULF_OF_SUEZ", "PORT_SAID"}))
    assert "CAPE_OF_GOOD_HOPE" in laden_vlcc_us and "PORT_SAID" not in laden_vlcc_us
    ras = next(p for p in PORTS if p.name == "Ras Tanura")
    rdam = next(p for p in PORTS if p.name == "Rotterdam")
    assert "PORT_SAID" in SEA_GRAPH.path(ras.node, rdam.node)
    laden_vlcc = SEA_GRAPH.path(ras.node, rdam.node, frozenset({"GULF_OF_SUEZ", "PORT_SAID"}))
    assert "CAPE_OF_GOOD_HOPE" in laden_vlcc and "PORT_SAID" not in laden_vlcc


def test_imo_check_digit():
    # IMO 9074729 (a real, well-known example): first six digits 907472 -> check digit 9
    assert imo_check_digit(907472) == 9


# ---------------------------------------------------------------- fleet generation


def test_fleet_is_deterministic_and_realistic():
    a = SimulatorConnector(fleet_size=100, aircraft=20, seed=42)
    b = SimulatorConnector(fleet_size=100, aircraft=20, seed=42)
    c = SimulatorConnector(fleet_size=100, aircraft=20, seed=43)
    assert [s.mmsi for s in a.fleet] == [s.mmsi for s in b.fleet]
    assert [(s.lat, s.lon, s.state) for s in a.fleet] == [(s.lat, s.lon, s.state) for s in b.fleet]
    assert [s.mmsi for s in a.fleet] != [s.mmsi for s in c.fleet]
    assert [x.icao24 for x in a.aircraft_fleet] == [x.icao24 for x in b.aircraft_fleet]

    mix = collections.Counter(s.vclass for s in a.fleet)
    assert mix[VesselClass.VLCC] == 18 and mix[VesselClass.SUEZMAX] == 20 and mix[VesselClass.AFRAMAX] == 30
    assert mix[VesselClass.LR2] == 10 and mix[VesselClass.LR1] == 7 and mix[VesselClass.MR] == 12 and mix[VesselClass.HANDY] == 3

    mmsis = [s.mmsi for s in a.fleet]
    assert len(set(mmsis)) == len(mmsis)
    assert all(100_000_000 <= m <= 999_999_999 for m in mmsis)
    assert all(str(m)[:3] in {"538", "636", "371", "477", "311", "248", "256", "219", "258"} for m in mmsis)
    imos = [s.static.imo for s in a.fleet]
    assert len(set(imos)) == len(imos)
    assert all(1_000_000 <= i <= 9_999_999 and imo_check_digit(i // 10) == i % 10 for i in imos)
    names = [s.static.name for s in a.fleet]
    assert len(set(names)) == len(names) and all(" " in n and n.isupper() for n in names)
    for s in a.fleet:
        tbl = SIM_CLASS_TABLE[s.vclass]
        assert abs(s.static.length_m - tbl["length_m"]) / tbl["length_m"] < 0.05
        assert abs(s.design_draught - tbl["design_draught_m"]) / tbl["design_draught_m"] < 0.05
        assert 0.88 < s.dwt / tbl["dwt_t"] < 1.12
        assert s.static.flag and s.static.ship_type in range(80, 90)
        assert isinstance(s.static, VesselStatic)
    modes = collections.Counter(s.report_mode for s in a.fleet)
    assert modes["never"] <= 12 and modes["late"] <= 30 and modes["prompt"] >= 60
    assert 2 <= sum(1 for s in a.fleet if s.state == VoyageState.FLOATING_STORAGE) <= 8


def test_fleet_size_allocation_for_odd_sizes():
    for n in (1, 7, 33, 420):
        c = SimulatorConnector(fleet_size=n, aircraft=1, seed=3)
        assert len(c.fleet) == n


# ---------------------------------------------------------------- voyage state machine


def test_state_machine_cycles_over_simulated_days():
    c = SimulatorConnector(fleet_size=120, aircraft=5, seed=11)
    t0 = c.sim_time
    for _ in range(4 * 90):  # 90 simulated days in 6 h steps
        c.advance(6 * 3600)
    assert c.sim_time - t0 == timedelta(days=90)
    visited = collections.Counter(st for s in c.fleet for _, st in s.transitions)
    for st in VoyageState:
        assert visited[st] > 0, f"state {st} never visited"
    assert all(len(s.transitions) >= 3 for s in c.fleet), "every ship should have cycled through several states"
    assert sum(s.voyages for s in c.fleet) >= 120

    # the state machine follows the allowed transition graph
    allowed = {
        VoyageState.LOADING: {VoyageState.LADEN_TRANSIT},
        VoyageState.LADEN_TRANSIT: {VoyageState.DISCHARGING, VoyageState.ANCHORED_WAITING, VoyageState.FLOATING_STORAGE},
        VoyageState.DISCHARGING: {VoyageState.BALLAST_TRANSIT},
        VoyageState.BALLAST_TRANSIT: {VoyageState.LOADING, VoyageState.ANCHORED_WAITING},
        VoyageState.FLOATING_STORAGE: {VoyageState.LADEN_TRANSIT},
        VoyageState.ANCHORED_WAITING: {VoyageState.LOADING, VoyageState.DISCHARGING},
    }
    for s in c.fleet:
        for (_, a), (_, b) in zip(s.transitions, s.transitions[1:]):
            assert b in allowed[a], (s.static.name, a, b)
    # the fleet stays on the planet and off the poles
    assert all(-60 < s.lat < 72 and -180 <= s.lon <= 180 for s in c.fleet)
    counts = c.state_counts()
    assert counts["LADEN_TRANSIT"] + counts["BALLAST_TRANSIT"] > 0.5 * len(c.fleet)


def test_port_stay_durations_and_nav_status():
    c = SimulatorConnector(fleet_size=60, aircraft=1, seed=5)
    seen_port = {VoyageState.LOADING: [], VoyageState.DISCHARGING: []}
    nav_by_state: dict[VoyageState, set[int]] = collections.defaultdict(set)
    for _ in range(4 * 40):
        c.advance(6 * 3600)
        for s in c.fleet:
            nav_by_state[s.state].add(s.nav_status)
            if s.state in seen_port:
                seen_port[s.state].append(s.hours_total)
    assert all(24 <= h <= 36 for h in seen_port[VoyageState.LOADING])
    assert all(24 <= h <= 48 for h in seen_port[VoyageState.DISCHARGING])
    assert nav_by_state[VoyageState.LOADING] == {5} and nav_by_state[VoyageState.DISCHARGING] == {5}
    assert nav_by_state[VoyageState.LADEN_TRANSIT] == {0} and nav_by_state[VoyageState.BALLAST_TRANSIT] == {0}
    assert nav_by_state[VoyageState.ANCHORED_WAITING] <= {1} and nav_by_state[VoyageState.FLOATING_STORAGE] <= {1}


def test_speeds_laden_vs_ballast_and_storage_drift():
    c = SimulatorConnector(fleet_size=150, aircraft=1, seed=9)
    laden, ballast, storage = [], [], []
    for _ in range(4 * 30):
        c.advance(6 * 3600)
        for s in c.fleet:
            if s.state == VoyageState.LADEN_TRANSIT:
                laden.append(s.sog)
            elif s.state == VoyageState.BALLAST_TRANSIT:
                ballast.append(s.sog)
            elif s.state == VoyageState.FLOATING_STORAGE:
                storage.append(s.sog)
    assert laden and ballast and storage
    assert 11.0 <= sum(laden) / len(laden) <= 13.0
    assert 12.3 <= sum(ballast) / len(ballast) <= 14.7
    assert sum(ballast) / len(ballast) > sum(laden) / len(laden)
    assert all(v < 1.0 for v in storage)


def test_ship_moves_along_route_at_plausible_distance():
    c = SimulatorConnector(fleet_size=40, aircraft=1, seed=2)
    ship = next(s for s in c.fleet if s.state == VoyageState.LADEN_TRANSIT and len(s.route) > 2)
    lat0, lon0 = ship.lat, ship.lon
    c.advance(6 * 3600)
    moved = haversine_nm(lat0, lon0, ship.lat, ship.lon)
    assert 40 < moved <= 6 * 14.5 * 1.1  # six hours at tanker speed, great-circle shortcuts aside


# ---------------------------------------------------------------- draught model


def test_draught_laden_vs_ballast_and_reporting_lag():
    c = SimulatorConnector(fleet_size=200, aircraft=1, seed=21)
    ratios: dict[VoyageState, list[float]] = collections.defaultdict(list)
    late_lags_seen = 0
    for _ in range(4 * 45):
        c.advance(6 * 3600)
        for s in c.fleet:
            ratios[s.state].append(s.true_draught / s.design_draught)
            if s.report_mode == "late" and s.pending_draught is not None and abs(s.reported_draught - s.true_draught) > 0.5:
                late_lags_seen += 1
    assert all(0.90 - 1e-6 <= r <= 0.98 + 1e-6 for r in ratios[VoyageState.LADEN_TRANSIT])
    assert all(0.90 - 1e-6 <= r <= 0.98 + 1e-6 for r in ratios[VoyageState.FLOATING_STORAGE])
    assert all(0.40 - 1e-6 <= r <= 0.48 + 1e-6 for r in ratios[VoyageState.BALLAST_TRANSIT])
    # while loading/discharging the draught sweeps between the two bands
    assert min(ratios[VoyageState.LOADING]) < 0.6 and max(ratios[VoyageState.LOADING]) > 0.8
    assert late_lags_seen > 0, "late reporters should be observed carrying a stale draught"
    # 'never' reporters keep the draught they had at the start, forever
    never = [s for s in c.fleet if s.report_mode == "never"]
    assert never
    first = {s.mmsi: s.reported_draught for s in never}
    for _ in range(4 * 20):
        c.advance(6 * 3600)
    assert all(s.reported_draught == first[s.mmsi] for s in never)
    # prompt reporters converge on the truth once at sea
    prompt_at_sea = [s for s in c.fleet if s.report_mode == "prompt" and s.pending_draught is None
                     and s.state in (VoyageState.LADEN_TRANSIT, VoyageState.BALLAST_TRANSIT)]
    assert prompt_at_sea and all(abs(s.reported_draught - s.true_draught) < 0.11 for s in prompt_at_sea)


def test_reported_draught_lag_is_six_to_48_hours():
    c = SimulatorConnector(fleet_size=300, aircraft=1, seed=4)
    lags = []
    for _ in range(4 * 30):
        before = {s.mmsi: s.pending_draught for s in c.fleet if s.report_mode == "late"}
        c.advance(6 * 3600)
        for s in c.fleet:
            if s.report_mode == "late" and s.pending_draught and before.get(s.mmsi) is None:
                lags.append((s.pending_draught[0] - c.sim_time).total_seconds() / 3600)
    assert lags
    assert all(6 * 0.7 - 6.01 <= lag <= 48 * 1.3 for lag in lags)  # scheduled <= 62 h ahead (minus the 6 h step)


def test_laden_fraction_and_cargo_tonnes():
    c = SimulatorConnector(fleet_size=50, aircraft=1, seed=8)
    for s in c.fleet:
        if s.state == VoyageState.LADEN_TRANSIT:
            assert s.laden_fraction > 0.8 and s.cargo_tonnes > 0.75 * s.dwt
        if s.state == VoyageState.BALLAST_TRANSIT:
            assert s.laden_fraction < 0.12
    assert c.laden_tonnes_at_sea() > 0


# ---------------------------------------------------------------- prices


def test_price_model_levels_and_anticorrelation_with_supply():
    pm = PriceModel(random.Random(1))
    day = datetime(2026, 1, 1, tzinfo=timezone.utc)
    bars = pm.daily_bar(day, 1e7)
    by = {b.symbol: b for b in bars}
    assert set(by) == {"CL=F", "BZ=F", "USO", "BNO"}
    assert 3.0 <= by["BZ=F"].close - by["CL=F"].close <= 5.0
    assert abs(by["USO"].close - by["CL=F"].close * 1.1) < 0.02      # real USO ~ 1.1 x WTI (WTI 70 -> USO ~77)
    assert abs(by["BNO"].close - by["BZ=F"].close * 0.42) < 0.02     # real BNO ~ 0.42 x Brent (Brent 75 -> BNO ~31)
    assert all(b.low <= b.close <= b.high and b.low <= b.open <= b.high for b in bars)
    # More supply on water (rising laden tonnage) should, on average, push prices down.
    diffs = []
    for seed in range(30):
        up, down = PriceModel(random.Random(seed)), PriceModel(random.Random(seed))
        for i in range(60):
            d = day + timedelta(days=i)
            up.daily_bar(d, 1e7 + i * 2e5 + 1e4 * ((i * 7919) % 13))
            down.daily_bar(d, 2.2e7 - i * 2e5 + 1e4 * ((i * 7919) % 13))
        diffs.append(down.wti - up.wti)
    assert sum(1 for d in diffs if d > 0) >= 24, diffs
    # intraday ticks move a little and keep symbols in step
    t = pm.tick(day + timedelta(hours=1), 3600)
    assert {x.symbol for x in t} == set(PriceModel.SYMBOLS)
    assert abs(t[0].close / by["CL=F"].close - 1) < 0.05


# ---------------------------------------------------------------- backfill + live step against a temp DB


@pytest.fixture()
def tmp_db(tmp_path: Path):
    db = run(Database(tmp_path / "sim-test.sqlite").connect())
    yield db
    run(db.close())


def test_backfill_writes_history(tmp_db: Database):
    fleet_size, days = 24, 60
    c = SimulatorConnector(fleet_size=fleet_size, aircraft=12, seed=3)
    end = datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc)

    async def go():
        counters = await c.backfill(tmp_db, days=days, end=end)
        cur = await tmp_db.conn.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM positions")
        n, first, last = await cur.fetchone()
        return counters, n, first, last

    counters, n, first, last = run(go())
    assert n >= fleet_size * 4 * days
    assert counters["positions"] == n
    assert first.startswith("2026-05-01") and last.startswith("2026-06-30")
    assert c.sim_time == end and c.backfilled

    cl = run(tmp_db.prices("CL=F", 1000))
    bz = run(tmp_db.prices("BZ=F", 1000))
    assert len(cl) >= days and len(bz) >= days
    # daily bars are stamped at the END of their day (23:59:59 UTC, Donald's finding 4a), never at midnight
    assert all((b.ts.hour, b.ts.minute, b.ts.second) == (23, 59, 59) for b in cl)
    assert all(a.ts == b.ts and 3.0 - 0.02 <= b.close - a.close <= 5.0 + 0.02 for a, b in zip(cl, bz))
    assert all(a.ts < b.ts for a, b in zip(cl, cl[1:]))
    assert len(run(tmp_db.prices("USO", 1000))) >= days and len(run(tmp_db.prices("BNO", 1000))) >= days
    assert all(b.source == "simulator:1d" for b in cl)  # finished daily bars carry the bar-size tag

    assert len(run(tmp_db.aircraft_count_history())) >= days
    vessels = run(tmp_db.list_vessels())
    assert len(vessels) == fleet_size
    assert all(v.vessel_class != VesselClass.UNKNOWN and v.dwt_t and v.length_m for v in vessels)
    assert sum(1 for v in vessels if v.destination) >= fleet_size * 0.9
    assert run(tmp_db.get_kv("sim:backfilled")) == end.isoformat()
    assert run(tmp_db.get_kv("sim:seed")) == "3"

    track = run(tmp_db.track(c.fleet[0].mmsi, hours=24 * 365))
    assert len(track) >= 4 * days
    assert all(isinstance(p, Position) and p.source == "simulator" and p.draught_m is not None for p in track)
    # cargo-relevant events are visible in the stored history: draught moves between bands over 60 days
    draughts = [p.draught_m for p in track]
    assert max(draughts) - min(draughts) > 0.3 * c.fleet[0].design_draught or c.fleet[0].report_mode == "never"


def test_ensure_backfilled_runs_once(tmp_db: Database):
    c = SimulatorConnector(fleet_size=6, aircraft=2, seed=12)
    c.BACKFILL_DAYS = 10

    async def go():
        first = await c.ensure_backfilled(tmp_db)
        cur = await tmp_db.conn.execute("SELECT COUNT(*) FROM positions")
        n1 = (await cur.fetchone())[0]
        c2 = SimulatorConnector(fleet_size=6, aircraft=2, seed=12)
        c2.BACKFILL_DAYS = 10
        second = await c2.ensure_backfilled(tmp_db)
        cur = await tmp_db.conn.execute("SELECT COUNT(*) FROM positions")
        n2 = (await cur.fetchone())[0]
        return first, second, n1, n2, c2

    first, second, n1, n2, c2 = run(go())
    assert first is True and second is False
    assert 6 * 40 <= n1 < 6 * 4 * 20, "BACKFILL_DAYS override must be honoured (10 days, not the 60-day default)"
    assert n2 == n1, "second start must not duplicate history"
    assert c2.backfilled and all(len(s.transitions) >= 1 for s in c2.fleet)


def test_live_step_persists_and_publishes(tmp_db: Database):
    from tankerwatch import models
    from tankerwatch.bus import bus

    c = SimulatorConnector(fleet_size=60, aircraft=10, speed_factor=60.0, seed=5)
    c._db = tmp_db
    got: dict[str, list] = collections.defaultdict(list)

    def handler(topic, data):
        got[topic].append(data)

    unsubs = [bus.subscribe(t, handler) for t in ("position", "static", "aircraft", "price")]
    try:
        async def go():
            await c.emit_all_statics()
            out = await c.step(3600)
            air = await c.emit_aircraft(300)
            ticks = await c.emit_price_tick(600)
            bars = await c.emit_daily(datetime(2026, 7, 1, tzinfo=timezone.utc))
            # The rows above are stamped at the simulator's clock, ~1 h ahead of the process clock; the
            # connector loop sets the offset before writing, so the test does the same for the reads below
            # (every "latest" read in db.py ignores rows after models.read_cap()).
            models.set_clock_offset(c.sim_time - models.realnow())
            cur = await tmp_db.conn.execute("SELECT COUNT(*) FROM positions")
            npos = (await cur.fetchone())[0]
            return out, air, ticks, bars, npos

        out, air, ticks, bars, npos = run(go())
    finally:
        for u in unsubs:
            u()
    assert len(out["positions"]) == 10  # fleet/6 per real second at speed_factor 60
    assert npos == 10
    assert len(got["static"]) >= 60 and len(got["position"]) == 10
    assert len(air) == 10 and len(got["aircraft"]) == 1 and all(a.source == "simulator" for a in air)
    assert all(a.on_ground or 8500 <= a.alt_m <= 12500 for a in air)
    assert all(a.on_ground or 200 <= a.velocity_ms <= 280 for a in air)
    assert len(ticks) == 4 and len(bars) == 4 and len(got["price"]) == 8
    assert len(run(tmp_db.list_vessels())) == 60
    try:
        assert len(run(tmp_db.list_aircraft(max_age_minutes=10 ** 9))) == 10
        assert c.status.state == "live" and c.status.messages > 0
        assert run(tmp_db.latest_price("CL=F")) is not None
    finally:
        models.set_clock_offset(None)


def test_step_emit_fraction_and_statics_on_change():
    c = SimulatorConnector(fleet_size=30, aircraft=1, seed=6)
    out = run(c.step(6 * 3600, emit_fraction=1.0, persist=False))
    assert len(out["positions"]) == 30
    changed = 0
    for _ in range(4 * 20):
        out = run(c.step(6 * 3600, emit_fraction=0.0, persist=False))
        changed += len(out["statics"])
        assert out["positions"] == []
        for st in out["statics"]:
            assert st.destination and st.destination.isupper()
    assert changed > 0


def test_emit_count_scales_with_speed_factor():
    slow = SimulatorConnector(fleet_size=420, aircraft=1, speed_factor=1.0, seed=1)
    fast = SimulatorConnector(fleet_size=420, aircraft=1, speed_factor=60.0, seed=1)
    assert fast._emit_count(1.0) == 70
    assert 1 <= slow._emit_count(1.0) < fast._emit_count(1.0)


def test_backfill_writes_region_stats_history(tmp_db: Database):
    """The signal needs supply-on-water / storage / loadings history on first start, not just positions."""
    c = SimulatorConnector(fleet_size=30, aircraft=6, seed=5)
    end = datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc)
    counters = run(c.backfill(tmp_db, days=20, end=end))
    rows = run(tmp_db.region_stats("GLOBAL", limit=1000))
    assert counters["region_stats"] > 0 and len(rows) >= 20
    assert counters["cargo"] >= 30 * 20 * 4 and len(run(tmp_db.latest_cargo())) == 30
    assert all(a.ts < b.ts for a, b in zip(rows, rows[1:]))
    assert rows[-1].ts == end and rows[-1].vessels == 30
    assert all(r.laden_bbl > 0 and r.laden_vessels > 0 for r in rows)
    assert sum(r.loadings_bbl_per_day for r in rows) > 0 and sum(r.discharges_bbl_per_day for r in rows) > 0
    all_rows = run(tmp_db.region_stats(limit=100000))
    regions = {r.region for r in all_rows}
    assert "GLOBAL" in regions and len(regions) > 5
    # estimate-based GLOBAL laden tonnes track the fleet's true cargo (reported draughts lag the truth a bit)
    g = rows[-1]
    assert g.laden_tonnes == pytest.approx(c.laden_tonnes_at_sea(), rel=0.35)


def test_simulation_clock_offset():
    from datetime import timedelta as _td
    from tankerwatch import models as m
    try:
        assert m.clock_offset() == _td(0)
        m.set_clock_offset(3600)
        assert abs((m.utcnow() - m.realnow()) - _td(hours=1)) < _td(seconds=2)
        m.set_clock_offset(_td(days=2))
        assert m.clock_offset() == _td(days=2)
    finally:
        m.set_clock_offset(None)
    assert m.clock_offset() == _td(0) and abs(m.utcnow() - m.realnow()) < _td(seconds=2)


# ---------------------------------------------------------------- price source tags (shared `prices` table)


def test_price_source_tags_distinguish_daily_bars_from_ticks():
    """Daily OHLC rows are 'simulator:1d', live ticks 'simulator:tick'; both still read as simulated."""
    pm = PriceModel(random.Random(5))
    day = datetime(2026, 6, 1, tzinfo=timezone.utc)
    bars = pm.daily_bar(day, 1.0e8)
    ticks = pm.tick(day + timedelta(minutes=5), 300.0)
    assert PRICE_SOURCE_DAILY == "simulator:1d" and PRICE_SOURCE_TICK == "simulator:tick"
    assert bars and all(b.source == "simulator:1d" for b in bars)
    assert ticks and all(t.source == "simulator:tick" for t in ticks)
    assert all(is_simulated(x.source) for x in bars + ticks) and is_simulated("simulator") and not is_simulated("yahoo:1d")
    # the Markets module's SimEquityFeed tags its synthetic bars 'sim:1d' / 'sim:5m'; both sides agree on startswith('sim')
    assert is_simulated("sim:5m") and is_simulated("sim:1d") and not is_simulated(None) and not is_simulated("")
    # the Markets module reads the bar size off the suffix: <n><m|h|d> or 'tick'
    import re
    tag = re.compile(r":(?:(\d+)(m|h|d)|tick)$")
    assert tag.search("simulator:1d").group(1, 2) == ("1", "d") and tag.search("simulator:tick") is not None


def test_connector_writes_tagged_prices(tmp_db):
    c = SimulatorConnector(fleet_size=4, aircraft=1, seed=2)
    c._db = tmp_db
    c.sim_time = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)
    run(c.emit_daily(datetime(2026, 6, 1, tzinfo=timezone.utc)))
    run(c.emit_price_tick(300.0))
    rows = run(tmp_db.prices("CL=F", 10))
    assert {r.source for r in rows} == {"simulator:1d", "simulator:tick"}
    # the day's bar is stamped at the end of the day, so it sorts after the noon tick (finding 4a)
    by_ts = sorted(rows, key=lambda r: r.ts)
    assert by_ts[-1].source == "simulator:1d" and by_ts[-1].ts == datetime(2026, 6, 1, 23, 59, 59, tzinfo=timezone.utc)
    assert by_ts[0].source == "simulator:tick" and by_ts[0].ts == datetime(2026, 6, 1, 12, tzinfo=timezone.utc)


def test_daily_bar_is_published_only_once_its_day_is_over(tmp_db):
    """Finding 4a: the bar written at the rollover into day D is stamped D 23:59:59; it is stored at once but
    published on the bus only when the simulated clock has passed that stamp (the next rollover)."""
    from tankerwatch import models
    from tankerwatch.bus import bus

    c = SimulatorConnector(fleet_size=4, aircraft=1, seed=5)
    c._db = tmp_db
    got: list = []
    unsub = bus.subscribe("price", lambda topic, data: got.append(data))
    try:
        day1 = datetime(2026, 6, 1, tzinfo=timezone.utc)
        c.sim_time = day1
        models.set_clock_offset(c.sim_time - models.realnow())
        bars = run(c.emit_daily(day1))
        assert all(b.ts == datetime(2026, 6, 1, 23, 59, 59, tzinfo=timezone.utc) for b in bars)
        assert got == [] and len(c._unpublished_daily) == len(bars)          # stored, not yet visible
        assert run(tmp_db.prices("USO", 5)) == []                             # the read cap hides it too
        # the clock passes the end of day 1: the stored bar becomes readable and is published
        c.sim_time = datetime(2026, 6, 2, tzinfo=timezone.utc)
        models.set_clock_offset(c.sim_time - models.realnow())
        bars2 = run(c.emit_daily(c.sim_time))
        assert [b.ts for b in got] == [b.ts for b in bars] and {b.symbol for b in got} == {b.symbol for b in bars}
        assert [b.source for b in run(tmp_db.prices("USO", 5))] == ["simulator:1d"]
        assert c._unpublished_daily == bars2
    finally:
        unsub()
        models.set_clock_offset(None)

