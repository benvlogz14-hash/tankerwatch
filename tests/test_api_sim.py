"""Simulation controls (`tankerwatch.api_sim`): /api/sim/status, /speed, /pause and the `sim` WS topic.

Same harness as tests/test_api.py: temp data dir, simulation mode, scheduler disabled (connector objects are
built but never started, so the SimulatorConnector exists with its configured speed_factor).
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import time
from datetime import timedelta
from pathlib import Path

# --- environment must be set before tankerwatch.config is imported -------------------------------
_TMP = Path(tempfile.mkdtemp(prefix="tw-sim-test-"))
os.environ["TW_APP__DATA_DIR"] = str(_TMP / "data")
os.environ["TW_CONFIG"] = str(_TMP / "config.yaml")
os.environ["TW_DATA_MODE"] = "simulation"
os.environ["TW_APP__NO_SCHEDULER"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tankerwatch import api as api_mod  # noqa: E402
from tankerwatch import api_sim  # noqa: E402
from tankerwatch.bus import bus  # noqa: E402
from tankerwatch.config import settings  # noqa: E402
from tankerwatch.models import clock_offset, set_clock_offset, utcnow  # noqa: E402
from tankerwatch.scheduler import SIMULATOR  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WEB_INDEX = ROOT / "web" / "index.html"


@pytest.fixture(scope="module", autouse=True)
def placeholder_index():
    created = False
    if not WEB_INDEX.exists():
        WEB_INDEX.parent.mkdir(parents=True, exist_ok=True)
        WEB_INDEX.write_text("<!doctype html><!-- tw-test-placeholder --><title>TankerWatch</title>")
        created = True
    yield
    if created and WEB_INDEX.exists() and "tw-test-placeholder" in WEB_INDEX.read_text():
        WEB_INDEX.unlink()


@pytest.fixture(scope="module")
def client():
    """App client with the sim router installed *after* the static mount (install() reorders the routes)."""
    import tankerwatch.db as dbmod
    settings.data.setdefault("app", {})["no_scheduler"] = "1"
    settings.data["app"]["data_dir"] = str(_TMP / "data")
    settings.data["data_mode"] = "simulation"
    dbmod._db = None
    app = api_mod.create_app()
    api_sim.install(app)
    api_sim.install(app)  # idempotent
    with TestClient(app) as c:
        yield c
    dbmod._db = None
    set_clock_offset(None)


@pytest.fixture(autouse=True)
def _sim_mode():
    settings.data["data_mode"] = "simulation"
    yield
    settings.data["data_mode"] = "simulation"


def _conn(client):
    return client.app.state.scheduler.connectors[SIMULATOR]


def _kv(client, key):
    return client.portal.call(client.app.state.db.get_kv, key)


# ------------------------------------------------------------------------------------ status
def test_install_registers_topic_and_routes(client):
    assert "sim" in api_mod.WS_TOPICS
    paths = client.get("/api/openapi.json").json()["paths"]
    assert {"/api/sim/status", "/api/sim/speed", "/api/sim/pause"} <= set(paths)
    # the static mount must stay last so /api/sim/* is matched first
    from starlette.routing import Mount
    assert isinstance(client.app.router.routes[-1], Mount)
    assert client.get("/").status_code == 200


def test_status_fields_present_and_typed(client):
    r = client.get("/api/sim/status")
    assert r.status_code == 200
    s = r.json()
    assert s["data_mode"] == "simulation"
    assert s["available"] is True
    assert isinstance(s["running"], bool) and s["running"] is False  # scheduler disabled: not ticking
    assert isinstance(s["paused"], bool)
    assert isinstance(s["factor"], (int, float)) and 1 <= s["factor"] <= 600
    assert isinstance(s["measured_sim_s_per_real_s"], (int, float))
    assert s["pace_source"] in ("measured", "nominal", "paused", "stopped")
    for key in ("simulated_clock", "sim_time", "real_ts"):
        assert isinstance(s[key], str) and "T" in s[key]
    assert s["simulated_clock"] == s["sim_time"]
    assert isinstance(s["clock_offset_s"], (int, float))
    assert isinstance(s["vessels"], int) and s["vessels"] > 0
    assert s["replay"]["replay_id"] is None
    assert set(s["replay"]) >= {"replay_id", "clock", "start", "end", "speed", "pct"}
    assert s["min_factor"] == 1.0 and s["max_factor"] == 600.0


def test_status_reads_replay_kv(client):
    db = client.app.state.db
    client.portal.call(db.set_kv, "sim:replay", '{"replay_id": "r-1", "start": "2025-01-01", "pct": 12.5}')
    try:
        rep = client.get("/api/sim/status").json()["replay"]
        assert rep["replay_id"] == "r-1" and rep["start"] == "2025-01-01" and rep["pct"] == 12.5
    finally:
        client.portal.call(db.set_kv, "sim:replay", "")
    assert client.get("/api/sim/status").json()["replay"]["replay_id"] is None


# ------------------------------------------------------------------------------------- speed
def test_speed_clamps_and_persists(client):
    conn = _conn(client)
    r = client.post("/api/sim/speed", json={"factor": 1000})
    assert r.status_code == 200
    assert r.json()["factor"] == 600.0 and conn.speed_factor == 600.0
    assert _kv(client, "sim:speed") == "600"

    r = client.post("/api/sim/speed", json={"factor": 0.25})
    assert r.status_code == 200 and r.json()["factor"] == 1.0 and conn.speed_factor == 1.0
    assert _kv(client, "sim:speed") == "1"

    r = client.post("/api/sim/speed", json={"factor": 120})
    assert r.json()["factor"] == 120.0 and conn.speed_factor == 120.0
    assert client.get("/api/sim/status").json()["factor"] == 120.0
    # nominal pace while the loop is not ticking is reported as 0 (stopped), not the knob
    assert client.get("/api/sim/status").json()["measured_sim_s_per_real_s"] == 0.0


@pytest.mark.parametrize("bad", ["0", "-5", '"abc"', "null", "NaN", "Infinity", "-Infinity"])
def test_speed_rejects_out_of_domain(client, bad):
    before = _conn(client).speed_factor
    r = client.post("/api/sim/speed", content='{"factor": %s}' % bad, headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    assert _conn(client).speed_factor == before
    assert client.post("/api/sim/speed", json={}).status_code == 422


def test_speed_409_outside_simulation_mode(client):
    settings.data["data_mode"] = "live"
    try:
        assert client.post("/api/sim/speed", json={"factor": 60}).status_code == 409
        assert client.post("/api/sim/pause", json={"paused": True}).status_code == 409
        s = client.get("/api/sim/status")
        assert s.status_code == 200 and s.json()["data_mode"] == "live"
    finally:
        settings.data["data_mode"] = "simulation"


def test_503_when_simulator_missing(client):
    sched = client.app.state.scheduler
    conn = sched.connectors.pop(SIMULATOR)
    try:
        assert client.post("/api/sim/speed", json={"factor": 60}).status_code == 503
        s = client.get("/api/sim/status").json()
        assert s["available"] is False and s["factor"] is None and s["vessels"] == 0
    finally:
        sched.connectors[SIMULATOR] = conn


# ------------------------------------------------------------------------------------- pause
def test_pause_stores_and_restores(client):
    conn = _conn(client)
    client.post("/api/sim/speed", json={"factor": 90})
    r = client.post("/api/sim/pause", json={"paused": True})
    assert r.status_code == 200
    s = r.json()
    assert s["paused"] is True and conn.speed_factor == 0.0
    assert s["factor"] == 90.0                      # the factor that will apply on resume
    assert s["measured_sim_s_per_real_s"] == 0.0 and s["pace_source"] == "paused"
    assert _kv(client, "sim:speed") == "90" and _kv(client, "sim:paused") == "1"
    # idempotent
    assert client.post("/api/sim/pause", json={"paused": True}).json()["paused"] is True
    assert conn.speed_factor == 0.0

    # a speed change while paused is stored but does not resume
    r = client.post("/api/sim/speed", json={"factor": 240})
    assert r.json()["paused"] is True and r.json()["factor"] == 240.0 and conn.speed_factor == 0.0
    assert _kv(client, "sim:speed") == "240"

    r = client.post("/api/sim/pause", json={"paused": False})
    s = r.json()
    assert s["paused"] is False and conn.speed_factor == 240.0 and s["factor"] == 240.0
    assert _kv(client, "sim:paused") == "0"
    assert client.post("/api/sim/pause", json={"paused": False}).json()["paused"] is False


def test_pause_with_speed_factor_zero_is_safe_for_simulator_math(client):
    """speed_factor 0 => sim_dt 0: the simulator's pure step functions must not divide by it."""
    conn = _conn(client)
    sim_dt = 0.0 * 60.0 * conn.TICK_REAL_SECONDS
    assert sim_dt == 0.0
    t0 = conn.sim_time
    conn.advance_ships_only(sim_dt)
    assert conn.sim_time == t0
    conn._advance_aircraft(sim_dt)
    assert conn._emit_count(conn.TICK_REAL_SECONDS) >= 1   # frac 0 -> still a valid sample size
    assert conn.prices.tick(conn.sim_time, sim_dt)      # price tick with sim_dt 0 does not raise


# --------------------------------------------------------------------------------------- pace
def test_pace_meter_computes_sim_seconds_per_real_second():
    m = api_sim.PaceMeter(window_s=5.0, min_span_s=0.2)
    assert m.pace() is None
    m.add(100.0, 1_000.0)
    assert m.pace() is None                        # one sample
    m.add(100.1, 1_006.0)
    assert m.pace() is None                        # span below the minimum
    m.add(101.0, 1_060.0)
    assert m.pace() == pytest.approx(60.0)         # x1 (60 sim s per real s)
    m.add(105.0, 1_060.0 + 4 * 3600.0)
    assert m.pace() == pytest.approx((3600.0 * 4 + 60.0) / 5.0)
    # samples older than the window fall out (keeping at least two)
    m.add(111.0, 1_060.0 + 4 * 3600.0 + 6 * 3600.0)
    assert m.pace() == pytest.approx(3600.0)
    # a clock that runs backwards (reset) never reports a negative pace
    m.reset()
    m.add(0.0, 500.0)
    m.add(1.0, 100.0)
    assert m.pace() == 0.0


def test_pace_meter_samples_utcnow_against_wall_clock():
    async def go():
        m = api_sim.PaceMeter()
        set_clock_offset(None)
        try:
            m.sample()
            set_clock_offset(timedelta(hours=1))   # the "simulator" jumps the clock an hour in ~0.3 s
            await asyncio.sleep(0.3)
            m.sample()
            pace = m.pace()
            assert pace is not None and 3600 / 1.0 < pace < 3600 / 0.25
        finally:
            set_clock_offset(None)
        assert clock_offset() == timedelta(0)

    asyncio.run(go())


def test_status_measures_pace_when_the_loop_ticks(client):
    """Fake a running simulator (alive task + clock jumps) and check status reports the measured pace."""
    conn = _conn(client)
    client.post("/api/sim/speed", json={"factor": 60})
    api_sim._meter(client.app).reset()

    async def sleeper():
        await asyncio.sleep(30)

    async def spawn():
        return [asyncio.get_running_loop().create_task(sleeper())]   # wrapped so portal.call does not await it

    task = client.portal.call(spawn)[0]
    conn._task = task
    try:
        set_clock_offset(timedelta(0))
        s0 = client.get("/api/sim/status").json()
        assert s0["running"] is True
        time.sleep(0.3)
        set_clock_offset(timedelta(seconds=300))   # 5 simulated minutes in ~0.3 real seconds
        time.sleep(0.05)
        s1 = client.get("/api/sim/status").json()
        assert s1["pace_source"] == "measured"
        assert 300 / 2.0 < s1["measured_sim_s_per_real_s"] < 300 / 0.25
        assert s1["clock_offset_s"] == pytest.approx(300.0, abs=1.0)
        # paused => 0 regardless of the clock samples
        p = client.post("/api/sim/pause", json={"paused": True}).json()
        assert p["measured_sim_s_per_real_s"] == 0.0
        client.post("/api/sim/pause", json={"paused": False})
    finally:
        conn._task = None
        client.portal.call(task.cancel)
        set_clock_offset(None)


# ----------------------------------------------------------------------------------- bus / ws
def test_speed_and_pause_publish_sim_topic_over_ws(client):
    with client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["topic"] == "hello" and "sim" in hello["data"]["topics"]
        n_status = len(client.get("/api/status").json()["connectors"])
        for _ in range(n_status):
            assert ws.receive_json()["topic"] == "status"
        client.post("/api/sim/speed", json={"factor": 30})
        frame = ws.receive_json()
        assert frame["topic"] == "sim"
        assert frame["data"]["event"] == "speed" and frame["data"]["factor"] == 30.0
        assert "measured_sim_s_per_real_s" in frame["data"] and frame["data"]["paused"] is False
        client.post("/api/sim/pause", json={"paused": True})
        frame = ws.receive_json()
        assert frame["topic"] == "sim" and frame["data"]["event"] == "paused" and frame["data"]["paused"] is True
        client.post("/api/sim/pause", json={"paused": False})
        frame = ws.receive_json()
        assert frame["data"]["event"] == "resumed" and frame["data"]["factor"] == 30.0


def test_bus_queue_receives_sim_events_directly(client):
    q = bus.queue({"sim"})
    try:
        client.post("/api/sim/speed", json={"factor": 45})
        topic, data = q.get_nowait()
        assert topic == "sim" and data["event"] == "speed" and data["factor"] == 45.0
    finally:
        bus.drop_queue(q)


def test_restore_persisted_applies_kv_speed_once(client):
    conn = _conn(client)
    db = client.app.state.db
    client.portal.call(db.set_kv, "sim:speed", "180")
    conn.speed_factor = 60.0
    client.app.state.sim_speed_restored = False
    applied = client.portal.call(api_sim.restore_persisted, client.app)
    assert applied == 180.0 and conn.speed_factor == 180.0
    assert client.portal.call(api_sim.restore_persisted, client.app) is None   # once per process
