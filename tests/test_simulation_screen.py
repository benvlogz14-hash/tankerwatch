"""Simulation screen: the page keeps to the agreed routes and can never trade; the stub serves the agreed shapes."""
from __future__ import annotations

import re
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import sim_stub

JS = (Path(__file__).resolve().parent.parent / "web" / "simulation.js").read_text(encoding="utf-8")


def test_page_only_posts_to_simulation_routes():
    posts = set(re.findall(r"send\('\w+', '([^']+)'", JS))
    assert posts == {"/api/sim/speed", "/api/sim/pause", "/api/research/sweep", "/api/research/pause", "/api/research/stop"}
    assert JS.count("'POST'") == 1 and JS.count("fetch(") == 1       # everything goes through one helper
    assert not re.search(r"/api/(trading|orders?|paper|config|connectors)", JS)


def test_page_text_rules():
    assert "Simulated results. " in JS and "do not predict profit" in JS and "never places orders" in JS
    assert "innerHTML" not in JS and "insertAdjacentHTML" not in JS
    assert "\u2014" not in JS and "\u2013" not in JS


def test_stub_serves_the_agreed_shapes():
    app = FastAPI()
    app.include_router(sim_stub.router)
    with TestClient(app) as c:
        assert c.post("/api/sim/speed", json={"factor": 9999}).json()["factor"] == 600
        assert c.post("/api/sim/pause", json={"paused": True}).json()["paused"] is True
        assert {"factor", "paused", "sim_time", "vessels"} <= set(c.get("/api/sim/status").json())
        body = {"grid": "default", "runs": 3, "days": 300, "scenarios": ["sim", "stress"], "jobs": 2}
        assert c.post("/api/research/sweep", json={**body, "scenarios": []}).status_code == 422
        assert c.post("/api/research/sweep", json=body).status_code == 200
        st = c.get("/api/research/status").json()
        assert set(st) == {"running", "done", "total", "rate_per_min", "eta_s", "current"} and st["running"] and st["total"] == 3
        for _ in range(100):
            if not c.get("/api/research/status").json()["running"]:
                break
            time.sleep(0.05)
        assert c.get("/api/research/status").json()["done"] == 3
        c.post("/api/sim/pause", json={"paused": False})
    run = sim_stub.fake_run(1, sim_stub.Sweep(**body))
    assert {"event", "run_id", "scenario", "metrics", "equity"} == set(run) and len(run["equity"]) <= 200


def test_replay_page_cannot_trade():
    js = (Path(__file__).resolve().parent.parent / "web" / "replay.js").read_text(encoding="utf-8")
    assert set(re.findall(r"[^c]act\(([^,]+),", js)) == {"path", "'/api/sim/replay'", "`${path(kept.id)}/stop`", "`${path(kept.id)}/step`"}   # "path" is the definition
    assert set(re.findall(r"/api/[a-z/]+", js)) == {"/api/sim/replay", "/api/sim/replay/", "/api/briefing"}   # the briefing is read, never written
    assert js.count("fetch(") == 1 and "innerHTML" not in js and "\u2014" not in js and "\u2013" not in js
    assert not re.search(r"/api/(trading|orders?|paper|config|connectors)", js)


def test_page_handles_every_message_the_controller_sends():
    root = Path(__file__).resolve().parent.parent
    doc = (root / "tankerwatch" / "research" / "control.py").read_text(encoding="utf-8").split('"""')[1]
    sent = {w for line in re.findall(r"\{event: ([^,]+(?:\|[^,]+)*),", doc) for w in re.findall(r'"(\w+)"', line)}
    assert {"run_done", "finished", "stopped", "error"} <= sent
    js = (root / "web" / "simulation.js").read_text(encoding="utf-8")
    assert not {e for e in sent if f"data.event === '{e}'" not in js}
    assert "data.runs" in js      # runs that share one message must not be lost


def test_speed_label_says_what_the_factor_means():
    """api_sim's factor is fleet-MINUTES per real second (x60 = one fleet hour each second); the slider label,
    the simulator LED detail and the replay date pickers must not pretend otherwise."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    js = (root / "web" / "simulation.js").read_text()
    assert "fleet-min per second" in js and "`x${f}`" not in js
    sim = (root / "tankerwatch" / "ingest" / "simulator.py").read_text()
    assert "fleet-min/s" in sim and "} time\")" not in sim
    replay = (root / "web" / "replay.js").read_text()
    assert "window.TW.nowMs" in replay   # pickers clamp to the app's own clock, which runs ahead of the PC's
