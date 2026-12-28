"""REST routes for replay training mode (SPEC Addendum 3). Included lazily from ``api.OPTIONAL_ROUTERS``.

    POST /api/sim/replay {start, end?, speed|mode, symbols?} -> session status incl. replay_id (409/422 on refusal)
    GET  /api/sim/replay/status                           -> running (or last) session
    POST /api/sim/replay/stop                             -> stop the running session
    GET  /api/sim/replay/{id}      POST /api/sim/replay/{id}/stop      GET /api/sim/replay/{id}/score
    POST /api/sim/replay/{id}/step (step mode: play one trading day)   POST /api/sim/replay/{id}/note {account, text}
    GET  /api/sim/replay/{id}/leakcheck                  -> leak check at the session's clock (tankerwatch.leakcheck)

Status and score both carry ``final`` (false while running: the score is "so far", to the clock), ``ended_at``
(the clock when the replay ended; the score is marked there, never at the planned ``end``) and ``hold_clock``
(the clock of the current/last step-mode hold, 23:59:59 of a trading day). ``/score`` never answers 409.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import replay
from .db import get_db

router = APIRouter()


class ReplayBody(BaseModel):
    start: str = Field(..., description="ISO date (YYYY-MM-DD) or datetime, UTC")
    end: Optional[str] = Field(None, description="ISO date/datetime; default: end of stored history (max 365 d)")
    speed: Optional[float] = Field(None, description="simulated minutes per real second, clamped 1..600 (default 60)")
    mode: Optional[str] = Field(None, description="'free' (default) or 'step': hold the clock after each trading day")
    symbols: Optional[list[str]] = Field(None, description="default USO, BNO, CL=F, BZ=F")


class NoteBody(BaseModel):
    account: str = Field("donald", description="who decided (donald | jeffrey | bot)")
    text: str = Field(..., description="the decision, the reason, what would prove it wrong")


async def _db(request: Request) -> Any:
    db = getattr(request.app.state, "db", None)
    return db if db is not None else await get_db()


def _simulator(request: Request) -> Any:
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


def _in_process_client(request: Request) -> Any:
    """An ``httpx.AsyncClient`` that calls this very app in-process (ASGI transport, no socket), so the leak
    check probes the HTTP routes the screens read (``leakcheck.HTTP_ROUTES``), not only the DB reads. Without
    one the API report never exercised a single route and said "no leak" while routes leaked (BR-6). ``None``
    when httpx is missing; the report then says which routes were skipped."""
    try:
        import httpx
    except ImportError:  # pragma: no cover - httpx ships with fastapi's test extras, not necessarily the app
        return None
    host = request.headers.get("host") or "127.0.0.1"
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=request.app), base_url=f"http://{host}",
                             headers={"host": host}, timeout=30.0)


def _raise(e: replay.ReplayError) -> None:
    detail: Any = str(e)
    if isinstance(e, replay.ReplayUncovered) and (e.earliest or e.latest):
        detail = {"error": str(e), "earliest": e.earliest.isoformat() if e.earliest else None,
                  "latest": e.latest.isoformat() if e.latest else None}
    raise HTTPException(e.status, detail)


async def _session_or_404(request: Request, replay_id: str) -> replay.ReplaySession:
    s = replay.get(replay_id)
    if s is None:
        s = await replay.load_from_kv(await _db(request), replay_id)
    if s is None:
        raise HTTPException(404, f"no replay with id {replay_id}")      # never the bare "Not Found" (screen reads that as "not installed")
    return s


@router.post("/api/sim/replay")
async def start(request: Request, body: ReplayBody) -> dict[str, Any]:
    try:
        s = await replay.start_replay(await _db(request), body.start, body.end, body.speed, body.symbols,
                                      simulator=_simulator(request), mode=body.mode,
                                      scheduler=getattr(request.app.state, "scheduler", None))
    except replay.ReplayError as e:
        _raise(e)
    return s.status_dict()


@router.get("/api/sim/replay/status")
async def status(request: Request) -> dict[str, Any]:
    s = replay.last()
    if s is None:
        raw = await (await _db(request)).get_kv(replay.KV_KEY)
        if raw:
            import json
            try:
                rec = json.loads(raw)
                s = await replay.load_from_kv(await _db(request), rec.get("replay_id", ""))
            except Exception:  # noqa: BLE001
                s = None
    if s is None:
        raise HTTPException(404, "no replay has run in this process")
    return s.status_dict()


@router.post("/api/sim/replay/stop")
async def stop_running(request: Request) -> dict[str, Any]:
    """Stop the running session. Every session whose status is ``running`` is stopped, not only the registered
    one, so no replay can survive a stop and keep driving the clock (founders audit BR-1)."""
    s = replay.active()
    if s is None and not replay.running_sessions():
        raise HTTPException(404, "no replay is running")
    result = await s.stop("stopped by user") if s is not None else None
    for other in replay.running_sessions():
        out = await other.stop("stopped by user")
        if result is None:
            result = out
    return result  # type: ignore[return-value]


@router.get("/api/sim/replay/{replay_id}")
async def get_one(request: Request, replay_id: str) -> dict[str, Any]:
    return (await _session_or_404(request, replay_id)).status_dict()


@router.post("/api/sim/replay/{replay_id}/stop")
async def stop_one(request: Request, replay_id: str) -> dict[str, Any]:
    return await (await _session_or_404(request, replay_id)).stop("stopped by user")


@router.get("/api/sim/replay/{replay_id}/score")
async def score(request: Request, replay_id: str) -> dict[str, Any]:
    return await (await _session_or_404(request, replay_id)).score()


@router.post("/api/sim/replay/{replay_id}/step")
async def step(request: Request, replay_id: str) -> dict[str, Any]:
    s = await _session_or_404(request, replay_id)
    try:
        return await s.step()
    except replay.ReplayError as e:
        _raise(e)


@router.post("/api/sim/replay/{replay_id}/note")
async def note(request: Request, replay_id: str, body: NoteBody) -> dict[str, Any]:
    s = await _session_or_404(request, replay_id)
    try:
        return await s.note(body.account, body.text)
    except replay.ReplayError as e:
        _raise(e)


@router.get("/api/sim/replay/{replay_id}/leakcheck")
async def leakcheck(request: Request, replay_id: str) -> dict[str, Any]:
    """docs/REPLAY-PROTOCOL.md step 3: is anything later than this replay's clock visible anywhere in the app?

    Probes every screen's reads at ``session.clock`` (``tankerwatch.leakcheck.run``) and returns the report
    (``ok``, ``leaks``, ``checks``). 404 with ``"no replay with id <id>"`` for an unknown id. The replay must be
    running for the report to describe it: on a finished session the process clock is elsewhere and the report
    says so (``clock.in_force``).
    """
    s = await _session_or_404(request, replay_id)
    from . import leakcheck as _leakcheck
    client = _in_process_client(request)
    try:
        report = await _leakcheck.run(await _db(request), s.clock, symbols=s.symbols, app_client=client)
    finally:
        if client is not None:
            await client.aclose()
    report["replay_id"] = s.id
    report["replay_status"] = s.status
    return report


__all__ = ["router", "ReplayBody"]
