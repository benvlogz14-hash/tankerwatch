"""Simulation screen controls for the fleet simulator (SPEC Addendum 3, "Simulation screen", backend part).

    POST /api/sim/speed  {factor}   -> set the simulator speed (simulated minutes per real second, clamped 1..600)
    POST /api/sim/pause  {paused}   -> freeze / continue the simulated world
    GET  /api/sim/status            -> {factor, paused, sim_time, vessels, owns_clock, running, replay}

Included lazily from ``api.OPTIONAL_ROUTERS``; ``/api/sim/replay*`` lives in :mod:`tankerwatch.api_replay`.
The routes go through :class:`~tankerwatch.ingest.simulator.SimulatorConnector`'s ``set_speed`` / ``pause`` /
``resume`` / ``clock_state`` so the running loop follows at once. While a replay owns the process clock the
simulator is frozen and ignores speed changes, so ``speed`` and ``pause`` answer **409** until the replay hands
the clock back (``replay.stop`` restores the speed it found). The screen never places orders; nothing here
touches the trading path.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .models import utcnow

router = APIRouter()

MIN_SPEED = 1.0
MAX_SPEED = 600.0


class SpeedBody(BaseModel):
    factor: float = Field(60.0, description="simulated minutes per real second, clamped 1..600")


class PauseBody(BaseModel):
    paused: bool = Field(True, description="true freezes the simulated world, false continues it")


def _simulator(request: Request) -> Any:
    """The running :class:`SimulatorConnector` from the scheduler, else ``None`` (never raises)."""
    sched = getattr(request.app.state, "scheduler", None)
    if sched is None:
        return None
    getter = getattr(sched, "simulator", None)
    if callable(getter):
        try:
            return getter()
        except Exception:  # noqa: BLE001
            return None
    return (getattr(sched, "connectors", None) or {}).get("simulator")


def _replay_status() -> Optional[dict[str, Any]]:
    try:
        from . import replay
        active = replay.active()
        return active.status_dict() if active is not None else None
    except Exception:  # noqa: BLE001 - optional module
        return None


def _require_sim(request: Request) -> Any:
    sim = _simulator(request)
    if sim is None:
        raise HTTPException(404, "simulator not running (data_mode is not simulation)")
    if getattr(sim, "owns_clock", True) is False:
        raise HTTPException(409, "a replay owns the clock; stop it (POST /api/sim/replay/stop) first")
    return sim


def _state(sim: Any) -> dict[str, Any]:
    if sim is not None and callable(getattr(sim, "clock_state", None)):
        state = dict(sim.clock_state())
    else:
        state = {"factor": 0.0, "paused": True, "sim_time": utcnow().isoformat(), "vessels": 0,
                 "owns_clock": False, "running": False}
    state["replay"] = _replay_status()
    return state


@router.post("/api/sim/speed")
async def api_sim_speed(request: Request, body: SpeedBody) -> dict[str, Any]:
    """Set the simulator speed (clamped to 1..600; use ``/api/sim/pause`` to stop the world)."""
    sim = _require_sim(request)
    factor = min(MAX_SPEED, max(MIN_SPEED, float(body.factor)))
    sim.set_speed(factor)
    return _state(sim)


@router.post("/api/sim/pause")
async def api_sim_pause(request: Request, body: PauseBody) -> dict[str, Any]:
    """Freeze (``paused: true``) or continue (``paused: false``, at the speed before the pause) the simulator."""
    sim = _require_sim(request)
    if body.paused:
        sim.pause()
    else:
        sim.resume()
    return _state(sim)


@router.get("/api/sim/status")
async def api_sim_status(request: Request) -> dict[str, Any]:
    """Speed, pause state, simulated clock, vessel count, clock ownership and the running replay (if any)."""
    return _state(_simulator(request))


__all__ = ["router", "MIN_SPEED", "MAX_SPEED"]
