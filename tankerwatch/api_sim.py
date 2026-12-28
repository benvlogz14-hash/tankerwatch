"""REST routes for the Simulation screen: speed, pause and status of the fleet simulator.

In api.py: ``app.include_router(api_sim.router)`` before the static mount and add :data:`SIM_TOPICS`
to ``WS_TOPICS`` — or call :func:`install` with the built app, which does both at runtime.

The simulator (:class:`tankerwatch.ingest.simulator.SimulatorConnector`) reads ``self.speed_factor``
on every 1 s real tick (``sim_dt = speed_factor * 60 * TICK_REAL_SECONDS``), so assigning the
attribute changes the pace live. It has no pause flag: *pause* here sets ``speed_factor`` to ``0.0``
(``sim_dt`` becomes 0, the simulated clock stands still; nothing in the simulator divides by the
factor or by ``sim_dt``) and remembers the previous factor in kv ``sim:speed`` for *resume*.

Bus / WebSocket topic ``sim`` (see docs/SIMULATION.md):

* ``{event: "speed", factor, measured_sim_s_per_real_s, paused, sim_time}``
* ``{event: "paused" | "resumed", factor, paused, sim_time, measured_sim_s_per_real_s}``
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import time
from collections import deque
from typing import Any, Optional

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.routing import Mount

from .bus import bus
from .models import clock_offset, realnow, utcnow
from .scheduler import SIMULATOR

log = logging.getLogger(__name__)

router = APIRouter()

#: Bus topics this module publishes; the integrator adds them to ``tankerwatch.api.WS_TOPICS``.
SIM_TOPICS: set[str] = {"sim"}

MIN_FACTOR = 1.0
MAX_FACTOR = 600.0
DEFAULT_FACTOR = 60.0
#: Speed factor that stands for "paused" on the connector (``sim_dt`` = 0).
PAUSED_FACTOR = 0.0

KV_SPEED = "sim:speed"
KV_PAUSED = "sim:paused"
KV_REPLAY = "sim:replay"

#: Real seconds of clock samples the pace measurement looks back over.
PACE_WINDOW_S = 5.0
#: Minimum real span between the oldest and newest sample for a measurement to count.
PACE_MIN_SPAN_S = 0.2
PACE_SAMPLE_INTERVAL_S = 1.0

#: Shape of ``status.replay`` until the replay commit fills it (kv ``sim:replay`` overrides any key).
EMPTY_REPLAY: dict[str, Any] = {"replay_id": None, "clock": None, "start": None, "end": None, "speed": None,
                                "pct": None}


# --------------------------------------------------------------------------- pace meter
class PaceMeter:
    """Measures simulated seconds per real second from ``utcnow()`` samples against a monotonic clock.

    Samples are ``(real_monotonic_s, simulated_ts)`` pairs; :meth:`pace` compares the oldest sample
    inside the look-back window with the newest one. Pure and loop-free so it can be unit-tested.
    """

    def __init__(self, window_s: float = PACE_WINDOW_S, min_span_s: float = PACE_MIN_SPAN_S) -> None:
        self.window_s = float(window_s)
        self.min_span_s = float(min_span_s)
        self._samples: deque[tuple[float, float]] = deque()

    def add(self, real_s: float, sim_epoch_s: float) -> None:
        """Record one sample (monotonic real seconds, simulated POSIX seconds) and drop stale ones."""
        self._samples.append((float(real_s), float(sim_epoch_s)))
        cutoff = real_s - self.window_s
        while len(self._samples) > 2 and self._samples[0][0] < cutoff:
            self._samples.popleft()

    def sample(self) -> None:
        """Record the current ``utcnow()`` against ``time.monotonic()``."""
        self.add(time.monotonic(), utcnow().timestamp())

    def pace(self) -> Optional[float]:
        """Simulated seconds per real second over the window, or ``None`` when not measurable yet."""
        if len(self._samples) < 2:
            return None
        (r0, s0), (r1, s1) = self._samples[0], self._samples[-1]
        span = r1 - r0
        if span < self.min_span_s:
            return None
        return max(0.0, (s1 - s0) / span)

    def reset(self) -> None:
        self._samples.clear()


def _meter(app: FastAPI) -> PaceMeter:
    meter = getattr(app.state, "sim_pace", None)
    if meter is None:
        meter = PaceMeter()
        app.state.sim_pace = meter
    return meter


def _ensure_sampler(app: FastAPI) -> None:
    """Start (once per app) a 1 Hz background sampler so the pace is measured between status polls.

    The task ends by itself once the scheduler reports it is no longer running (app shutdown).
    """
    task: Optional[asyncio.Task] = getattr(app.state, "sim_pace_task", None)
    if task is not None and not task.done():
        return
    meter = _meter(app)

    async def sampler() -> None:
        try:
            while True:
                meter.sample()
                await asyncio.sleep(PACE_SAMPLE_INTERVAL_S)
                sched = getattr(app.state, "scheduler", None)
                if sched is not None and not getattr(sched, "running", True):
                    return
        except asyncio.CancelledError:  # pragma: no cover - loop shutdown
            return

    app.state.sim_pace_task = asyncio.get_running_loop().create_task(sampler(), name="sim:pace-sampler")


# --------------------------------------------------------------------------- helpers
def _sched(request: Request) -> Any:
    return request.app.state.scheduler


def _db(request: Request) -> Any:
    return request.app.state.db


def sim_connector(sched: Any) -> Optional[Any]:
    """The :class:`SimulatorConnector` instance the scheduler built, or ``None`` if the module was skipped."""
    connectors = getattr(sched, "connectors", None) or {}
    return connectors.get(SIMULATOR)


def connector_running(conn: Any) -> bool:
    """True while the connector's supervise task is alive (its ``run()`` loop is ticking)."""
    task = getattr(conn, "_task", None)
    return task is not None and not task.done()


def is_paused(conn: Any) -> bool:
    try:
        return float(getattr(conn, "speed_factor", DEFAULT_FACTOR)) <= PAUSED_FACTOR
    except (TypeError, ValueError):
        return False


def clamp_factor(factor: float) -> float:
    """Clamp a positive, finite factor into ``[MIN_FACTOR, MAX_FACTOR]``."""
    return float(min(MAX_FACTOR, max(MIN_FACTOR, float(factor))))


def _validate_factor(factor: Any) -> float:
    try:
        f = float(factor)
    except (TypeError, ValueError):
        raise HTTPException(422, "factor must be a number") from None
    if not math.isfinite(f) or f <= 0:
        raise HTTPException(422, f"factor must be a positive finite number ({MIN_FACTOR:g}..{MAX_FACTOR:g})")
    return clamp_factor(f)


def _replay_owns_clock() -> bool:
    """True while a blind replay (``tankerwatch.replay``) has taken over the process clock."""
    try:
        from . import replay
        return replay.active() is not None
    except Exception:
        return False


def _require_simulation(sched: Any) -> Any:
    """409 unless data_mode is simulation; 503 when the simulator connector is missing.

    Also 409 while a replay owns the clock: the simulator is frozen then and ignores speed changes
    until the replay hands the clock back (``replay.stop`` restores the speed it found).
    """
    if _replay_owns_clock():
        raise HTTPException(409, "a replay owns the clock; stop it (POST /api/sim/replay/{id}/stop) first")
    if sched.data_mode != "simulation":
        raise HTTPException(409, f"simulator controls need data_mode=simulation (current: {sched.data_mode})")
    conn = sim_connector(sched)
    if conn is None:
        raise HTTPException(503, "simulator connector unavailable: " + str(
            (getattr(sched, "skipped", None) or {}).get(SIMULATOR, "not built yet")))
    return conn


async def _stored_speed(db: Any) -> Optional[float]:
    with contextlib.suppress(Exception):
        raw = await db.get_kv(KV_SPEED)
        if raw:
            f = float(raw)
            if math.isfinite(f) and f > 0:
                return clamp_factor(f)
    return None


async def _store_speed(db: Any, factor: float) -> None:
    with contextlib.suppress(Exception):
        await db.set_kv(KV_SPEED, f"{float(factor):g}")


async def _store_paused(db: Any, paused: bool) -> None:
    with contextlib.suppress(Exception):
        await db.set_kv(KV_PAUSED, "1" if paused else "0")


async def _replay_info(db: Any, sim_time_iso: str) -> dict[str, Any]:
    info = dict(EMPTY_REPLAY)
    info["clock"] = sim_time_iso
    with contextlib.suppress(Exception):  # live session first (tankerwatch.replay), kv as the fallback
        from . import replay
        active = replay.active()
        if active is not None:
            info.update(active.status_dict())
            return info
    with contextlib.suppress(Exception):
        raw = await db.get_kv(KV_REPLAY)
        if raw:
            data = json.loads(raw)
            if isinstance(data, dict):
                info.update(data)
    return info


async def restore_persisted(app: FastAPI) -> Optional[float]:
    """Apply kv ``sim:speed`` to the running simulator once per process (after a restart).

    Called lazily by the first ``/api/sim`` request; the integrator may call it right after
    ``sched.start()`` in the lifespan to apply the stored speed at boot. A pause does not survive a
    restart (the connector always starts at its configured factor). Returns the applied factor.
    """
    if getattr(app.state, "sim_speed_restored", False):
        return None
    app.state.sim_speed_restored = True
    sched = getattr(app.state, "scheduler", None)
    db = getattr(app.state, "db", None)
    if sched is None or db is None or sched.data_mode != "simulation":
        return None
    conn = sim_connector(sched)
    if conn is None:
        return None
    stored = await _stored_speed(db)
    await _store_paused(db, False)
    if stored is None:
        return None
    conn.speed_factor = stored
    log.info("simulator speed restored from kv: x%g", stored)
    return stored


# --------------------------------------------------------------------------- status
async def build_status(app: FastAPI) -> dict[str, Any]:
    """The ``GET /api/sim/status`` document (also attached to every ``sim`` bus event)."""
    sched = app.state.scheduler
    db = app.state.db
    meter = _meter(app)
    meter.sample()
    conn = sim_connector(sched)
    running = connector_running(conn) if conn is not None else False
    paused = is_paused(conn) if conn is not None else False
    if conn is None:
        factor: Optional[float] = None
    elif paused:
        factor = await _stored_speed(db) or DEFAULT_FACTOR
    else:
        factor = float(conn.speed_factor)

    measured = meter.pace()
    if paused or not running:
        pace, pace_source = 0.0, "paused" if paused else "stopped"
    elif measured is None:
        pace, pace_source = float(factor or 0.0) * 60.0, "nominal"
    else:
        pace, pace_source = round(measured, 2), "measured"

    now = utcnow()
    sim_iso = now.isoformat()
    off = clock_offset().total_seconds()
    fleet = getattr(conn, "fleet", None)
    return {
        "data_mode": sched.data_mode,
        "available": conn is not None,
        "running": running,
        "paused": paused,
        "factor": factor,
        "measured_sim_s_per_real_s": pace,
        "pace_source": pace_source,
        "simulated_clock": sim_iso,
        "sim_time": sim_iso,
        "real_ts": realnow().isoformat(),
        "clock_offset_s": round(off, 1),
        "vessels": len(fleet) if fleet is not None else 0,
        "min_factor": MIN_FACTOR,
        "max_factor": MAX_FACTOR,
        "replay": await _replay_info(db, sim_iso),
    }


async def _publish(event: str, status: dict[str, Any]) -> None:
    await bus.publish("sim", {"event": event, "factor": status["factor"], "paused": status["paused"],
                              "sim_time": status["sim_time"],
                              "measured_sim_s_per_real_s": status["measured_sim_s_per_real_s"]})


# --------------------------------------------------------------------------- routes
class SpeedBody(BaseModel):
    factor: float = Field(..., description=f"simulated minutes per real second, clamped to {MIN_FACTOR:g}..{MAX_FACTOR:g}")


class PauseBody(BaseModel):
    paused: bool


@router.get("/api/sim/status")
async def get_status(request: Request) -> dict[str, Any]:
    await restore_persisted(request.app)
    _ensure_sampler(request.app)
    return await build_status(request.app)


@router.post("/api/sim/speed")
async def post_speed(body: SpeedBody, request: Request) -> dict[str, Any]:
    """Set the simulator's speed factor live. ``factor`` must be a positive finite number (422 otherwise);
    it is clamped into ``[1, 600]``. 409 outside simulation mode. While paused the new factor is stored and
    applied on resume."""
    await restore_persisted(request.app)
    sched = _sched(request)
    conn = _require_simulation(sched)
    factor = _validate_factor(body.factor)
    db = _db(request)
    await _store_speed(db, factor)
    if not is_paused(conn):
        conn.speed_factor = factor
    log.info("simulator speed set to x%g%s", factor, " (paused; applies on resume)" if is_paused(conn) else "")
    _ensure_sampler(request.app)
    status = await build_status(request.app)
    await _publish("speed", status)
    return status


@router.post("/api/sim/pause")
async def post_pause(body: PauseBody, request: Request) -> dict[str, Any]:
    """Pause (``speed_factor`` -> 0, clock stands still) or resume (restore kv ``sim:speed``) the simulator."""
    await restore_persisted(request.app)
    sched = _sched(request)
    conn = _require_simulation(sched)
    db = _db(request)
    was_paused = is_paused(conn)
    if body.paused and not was_paused:
        await _store_speed(db, clamp_factor(conn.speed_factor))
        conn.speed_factor = PAUSED_FACTOR
        await _store_paused(db, True)
        _meter(request.app).reset()
        log.info("simulator paused")
    elif not body.paused and was_paused:
        conn.speed_factor = await _stored_speed(db) or DEFAULT_FACTOR
        await _store_paused(db, False)
        _meter(request.app).reset()
        log.info("simulator resumed at x%g", conn.speed_factor)
    _ensure_sampler(request.app)
    status = await build_status(request.app)
    if body.paused != was_paused:
        await _publish("paused" if body.paused else "resumed", status)
    return status


# --------------------------------------------------------------------------- install
def install(app: FastAPI) -> FastAPI:
    """Include the router on an already built app and register :data:`SIM_TOPICS` for ``/ws``.

    Safe to call after the static ``/`` mount: mounts are moved back to the end of the route table so
    the new ``/api/sim/*`` routes are matched first. Idempotent.
    """
    if getattr(app.state, "sim_installed", False):
        return app
    app.include_router(router)
    routes = app.router.routes
    mounts = [r for r in routes if isinstance(r, Mount)]
    for m in mounts:
        routes.remove(m)
    routes.extend(mounts)
    with contextlib.suppress(Exception):
        from . import api as api_mod
        api_mod.WS_TOPICS.update(SIM_TOPICS)
    app.state.sim_installed = True
    log.debug("simulation controls installed (%d routes, topics %s)", len(router.routes), sorted(SIM_TOPICS))
    return app


__all__ = ["router", "install", "SIM_TOPICS", "PaceMeter", "build_status", "restore_persisted", "sim_connector",
           "clamp_factor", "MIN_FACTOR", "MAX_FACTOR", "DEFAULT_FACTOR"]
