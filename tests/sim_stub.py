"""Stand-in for the Simulation screen's backend (SPEC Addendum 3), for tests only. The product backend lives elsewhere.

Serves the agreed request and response shapes and publishes the `sim` and `research` topics. Speed and pause act on the
real fleet simulator when one is running; the sweeps are random walks, not research.
Run the real app with it:  python tests/sim_stub.py [port] [--missing]     (--missing leaves the routes out)
"""
from __future__ import annotations

import asyncio
import math
import os
import random
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException, APIRouter, Request
from pydantic import BaseModel, Field

router = APIRouter()
J: dict[str, Any] = {"running": False, "paused": False, "done": 0, "total": 0, "current": [], "task": None, "t0": 0.0}
F: dict[str, Any] = {"factor": 60.0, "paused": False}


class Speed(BaseModel):
    factor: float


class Pause(BaseModel):
    paused: bool


class Sweep(BaseModel):
    grid: Literal["default", "wide"] = "default"
    runs: int = Field(200, ge=1, le=100_000)
    days: int = Field(120, ge=10, le=5000)
    scenarios: list[Literal["sim", "stress", "bootstrap"]] = Field(["sim"], min_length=1)
    jobs: int = Field(2, ge=1, le=64)


def _sim(request: Request) -> Any:
    sched = getattr(request.app.state, "scheduler", None)
    return sched.connectors.get("simulator") if sched else None


async def _apply(request: Request) -> dict[str, Any]:
    from tankerwatch.bus import bus
    from tankerwatch.models import utcnow
    sim = _sim(request)
    if sim:
        sim.speed_factor = 0.0 if F["paused"] else F["factor"]
    if not F.get("ticker") or F["ticker"].done():
        async def tick() -> None:
            while True:
                await bus.publish("sim", {"sim_time": utcnow().isoformat(), "factor": F["factor"], "paused": F["paused"]})
                await asyncio.sleep(1)
        F["ticker"] = asyncio.create_task(tick())
    out = {"factor": F["factor"], "paused": F["paused"], "sim_time": utcnow().isoformat()}
    return {**out, "vessels": len(sim.fleet) if sim else 0}


@router.post("/api/sim/speed")
async def speed(body: Speed, request: Request) -> dict[str, Any]:
    F["factor"] = min(600.0, max(1.0, body.factor))
    return await _apply(request)


@router.post("/api/sim/pause")
async def pause(body: Pause, request: Request) -> dict[str, Any]:
    F["paused"] = body.paused
    return await _apply(request)


@router.get("/api/sim/status")
async def sim_status(request: Request) -> dict[str, Any]:
    return await _apply(request)


def fake_run(i: int, body: Sweep) -> dict[str, Any]:
    rng, day0 = random.Random(i), 1_700_000_000_000
    v = hold = peak = 100_000.0
    dd, eq = 0.0, [[day0, v]]
    for d in range(body.days):
        r = rng.gauss(0, 0.02)
        hold *= math.exp(r)
        v *= math.exp(r * rng.random() * 0.6 - 0.0001)
        peak = max(peak, v)
        dd = max(dd, 1 - v / peak)
        eq.append([day0 + (d + 1) * 86_400_000, round(v, 2)])
    k = max(1, math.ceil(len(eq) / 200))
    ret, bench = v / 1e5 - 1, hold / 1e5 - 1
    return {"event": "run_done", "run_id": f"r{i:05d}", "scenario": body.scenarios[i % len(body.scenarios)], "equity": eq[::k],
            "metrics": {"total_return": ret, "max_drawdown": dd, "sharpe": rng.gauss(0.2, 0.8), "vs_benchmark": ret - bench}}


async def _sweep(body: Sweep) -> None:
    from tankerwatch.bus import bus
    day0 = 1_700_000_000_000
    await bus.publish("research", {"event": "sweep_started", "sweep_id": "s1", "total": body.runs, "benchmark": [[day0 + d * 86_400_000, 1e5 + 100 * d] for d in range(body.days)]})
    await asyncio.sleep(1)
    try:
        for i in range(body.runs):
            J["current"] = [{"run_id": f"r{j:05d}", "scenario": body.scenarios[j % len(body.scenarios)], "params": {"lookback_days": 30 + j % 5 * 15, "entry": 0.25}}
                            for j in range(i, min(body.runs, i + body.jobs))]
            await asyncio.sleep(0.1)
            while J["paused"]:
                await asyncio.sleep(0.05)
            run = fake_run(i, body)
            await bus.publish("research", run)
            J["done"] = i + 1
        await bus.publish("research", {"event": "finished", "sweep_id": "s1", "done": J["done"], "total": body.runs})
    finally:
        J.update(running=False, paused=False, current=[])


@router.post("/api/research/sweep")
async def sweep(body: Sweep) -> dict[str, Any]:
    J.update(running=True, paused=False, done=0, total=body.runs, t0=time.monotonic())
    J["task"] = asyncio.create_task(_sweep(body))
    return {"ok": True}


@router.post("/api/research/pause")
async def research_pause(body: Pause) -> dict[str, Any]:
    J["paused"] = body.paused
    return {"ok": True}


@router.post("/api/research/stop")
async def research_stop() -> dict[str, Any]:
    if J["task"]:
        J["task"].cancel()
    return {"ok": True}


@router.get("/api/research/status")
async def research_status() -> dict[str, Any]:
    rate = J["done"] / max(0.1, time.monotonic() - J["t0"]) * 60 if J["running"] else 0.0
    return {"running": J["running"], "done": J["done"], "total": J["total"], "rate_per_min": rate,
            "eta_s": (J["total"] - J["done"]) / rate * 60 if rate else None, "current": J["current"]}


P: dict[str, Any] = {}


@router.post("/api/sim/replay")
async def replay_start(body: dict[str, Any]) -> dict[str, Any]:
    P.update(id=f"replay-{P.get('n', 0) + 1}", n=P.get("n", 0) + 1, t0=time.monotonic(), status="running", body=body, day=0, notes=[])
    return {"replay_id": P["id"]}


def _clock() -> str:
    return f"2026-12-{1 + P['day']:02d}T21:00:00Z"


@router.post("/api/sim/replay/{rid}/step")
async def replay_step(rid: str) -> dict[str, Any]:
    P["day"] += 1
    if P["day"] >= 3:                  # a three day replay
        P["status"] = "done"
    return {"ok": True}


@router.post("/api/sim/replay/{rid}/note")
async def replay_note(rid: str, body: dict[str, Any]) -> dict[str, Any]:
    P["notes"].append({"ts": _clock(), "account": body["account"], "text": body["text"]})
    return {"ok": True}


@router.post("/api/sim/replay/{rid}/stop")
async def replay_stop(rid: str) -> dict[str, Any]:
    P["status"] = "stopped"
    return {"ok": True}


@router.get("/api/sim/replay/{rid}")
async def replay_status(rid: str) -> dict[str, Any]:
    if rid != P.get("id"):
        raise HTTPException(404, "No such replay")
    if P["body"].get("mode") == "step":
        return {"replay_id": rid, "status": P["status"], "mode": "step", "waiting": P["status"] == "running", "clock": _clock(), "start": P["body"]["start"],
                "end": "2026-12-04", "speed": 0, "pct": P["day"] / 3 * 100}
    pct = min(100.0, (time.monotonic() - P["t0"]) * 20)          # five seconds from start to end
    if pct >= 100 and P["status"] == "running":
        P["status"] = "done"
    return {"replay_id": rid, "status": P["status"], "mode": "free", "waiting": False, "clock": "2026-12-01T12:00:00Z", "start": P["body"]["start"], "end": "2026-12-28",
            "speed": P["body"]["speed"], "pct": pct}


@router.get("/api/sim/replay/{rid}/score")
async def replay_score(rid: str) -> dict[str, Any]:
    """Made up. The _pct numbers are in percent: 1.2 is 1.2%."""
    row = {"start_equity": 100000.0, "end_equity": 101200.0, "return_pct": 1.2, "max_drawdown_pct": 3.0, "n_trades": 4}
    return {"accounts": {"donald": row, "bot": {**row, "return_pct": -0.4}, "jeffrey": {**row, "return_pct": 0.0, "n_trades": 0}},
            "benchmark_uso": {"return_pct": 2.0, "max_drawdown_pct": 5.0}, "notes": P["notes"]}


def build(missing: bool = False) -> Any:
    """The real app plus these routes, and the script tag if index.html does not have it yet."""
    from fastapi.responses import HTMLResponse
    from tankerwatch import api
    api.WS_TOPICS |= {"sim", "research"}
    app = api.create_app()
    extra = APIRouter()

    @extra.get("/", include_in_schema=False)
    async def index() -> HTMLResponse:
        page, tag = (Path(api.WEB_DIR) / "index.html").read_text(encoding="utf-8"), '<script src="research.js"></script><script src="replay.js"></script><script src="simulation.js"></script>'
        return HTMLResponse(page if tag in page else page.replace("</body>", tag + "</body>"))
    if not missing:
        from tankerwatch import api_research
        extra.include_router(router)
        extra.include_router(api_research.router)
    n = len(app.router.routes)
    app.include_router(extra)
    new = app.router.routes[n:]          # ahead of the static files mounted at "/"
    app.router.routes[:] = new + app.router.routes[:n]
    return app


if __name__ == "__main__":
    tmp = tempfile.mkdtemp(prefix="tw-simstub-")
    os.environ.update(TW_CONFIG=f"{tmp}/config.yaml", TW_APP__DATA_DIR=tmp)
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import uvicorn
    ports = [int(a) for a in sys.argv[1:] if a.isdigit()]
    uvicorn.run(build("--missing" in sys.argv), host="127.0.0.1", port=ports[0] if ports else 8841, log_level="warning")
