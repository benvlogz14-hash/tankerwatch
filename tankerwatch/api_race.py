"""REST route for the Race screen. Read only."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from .analytics import wednesday
from .db import get_db
from .trading import pulse, race

router = APIRouter()


@router.get("/api/race")
async def get_race(request: Request) -> dict[str, Any]:
    sched = getattr(request.app.state, "scheduler", None)
    return await race.status(await get_db(), getattr(sched, "data_mode", "") == "live")


@router.get("/api/pulse")
async def get_pulse(request: Request) -> dict[str, Any]:
    sched = getattr(request.app.state, "scheduler", None)
    return await pulse.status(await get_db(), getattr(sched, "data_mode", "") == "live")


@router.get("/api/wednesday")
async def get_wednesday(request: Request) -> dict[str, Any]:
    sched = getattr(request.app.state, "scheduler", None)
    return await wednesday.status(await get_db(), getattr(sched, "data_mode", "") == "live")
