"""``/api/sim/speed|pause|status`` (Simulation screen controls, SPEC Addendum 3) against a simulator instance."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

_TMP = Path(tempfile.mkdtemp(prefix="tw-apisim-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_CONFIG", str(_TMP / "config.yaml"))
os.environ.setdefault("TW_APP__NO_SCHEDULER", "1")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tankerwatch.config import settings  # noqa: E402
from tankerwatch.ingest.simulator import SimulatorConnector  # noqa: E402


@pytest.fixture()
def client(tmp_path: Path):
    import tankerwatch.db as dbmod
    from tankerwatch import api as api_mod
    settings.data.setdefault("app", {})["no_scheduler"] = "1"
    settings.data["app"]["data_dir"] = str(tmp_path)
    settings.data["data_mode"] = "simulation"
    dbmod._db = None
    app = api_mod.create_app()
    with TestClient(app) as c:
        c.app_ref = app  # type: ignore[attr-defined]
        yield c
    dbmod._db = None


def test_sim_routes_without_a_simulator(client):
    client.app_ref.state.scheduler = SimpleNamespace(simulator=lambda: None)     # e.g. data_mode live
    st = client.get("/api/sim/status").json()
    assert st["paused"] is True and st["factor"] == 0 and st["replay"] is None and st["running"] is False
    assert client.post("/api/sim/speed", json={"factor": 120}).status_code == 404
    assert client.post("/api/sim/pause", json={"paused": True}).status_code == 404


def test_sim_speed_pause_status_and_replay_clock_guard(client):
    sim = SimulatorConnector(fleet_size=12, aircraft=1, speed_factor=60.0, seed=3)
    client.app_ref.state.scheduler = SimpleNamespace(simulator=lambda: sim)

    st = client.get("/api/sim/status").json()
    assert st["factor"] == 60.0 and st["paused"] is False and st["vessels"] == 12 and st["owns_clock"] is True
    assert st["replay"] is None and "sim_time" in st

    r = client.post("/api/sim/speed", json={"factor": 5000})
    assert r.status_code == 200 and r.json()["factor"] == 600.0 and sim.speed_factor == 600.0
    assert client.post("/api/sim/speed", json={"factor": 0}).json()["factor"] == 1.0    # pause is a separate verb
    assert client.post("/api/sim/speed", json={"factor": 120}).json()["factor"] == 120.0

    r = client.post("/api/sim/pause", json={"paused": True})
    assert r.status_code == 200 and r.json()["paused"] is True and sim.paused
    r = client.post("/api/sim/pause", json={"paused": False})
    assert r.json()["paused"] is False and r.json()["factor"] == 120.0                   # resumes at the old speed

    sim.release_clock()                                                                  # a replay took the clock
    assert client.post("/api/sim/speed", json={"factor": 60}).status_code == 409
    assert client.post("/api/sim/pause", json={"paused": False}).status_code == 409
    assert client.get("/api/sim/status").json()["owns_clock"] is False
    sim.reclaim_clock(resume=False)
    assert client.post("/api/sim/speed", json={"factor": 60}).status_code == 200
