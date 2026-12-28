"""Route behind the pre-trade briefing. Include `router` in the app before the static files are mounted at "/"."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from .analytics import briefing
from .db import get_db

router = APIRouter()


@router.get("/api/briefing")
async def get_briefing(symbol: str = Query("USO", pattern=r"^[A-Za-z0-9.=^_-]{1,15}$")) -> dict[str, Any]:
    """Everything the app has collected, with the age of each source. `ready` is false while a required one is missing or old."""
    return await briefing.build(await get_db(), symbol)
