"""REST routes for the Compare screen. In api.py: `app.include_router(api_compare.router)` before the static mount."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from .analytics import compare
from .db import get_db

router = APIRouter()


class TagBody(BaseModel):
    date: str
    tag: str = ""  # empty removes the tag


@router.get("/api/compare/days")
async def get_days(days: int = Query(60, ge=1, le=400), rule: str = "quantile", x: float = Query(2.0, gt=0)) -> list[dict[str, Any]]:
    try:
        return await compare.list_days(await get_db(), days, rule, x)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@router.put("/api/compare/tag")
async def put_tag(body: TagBody) -> dict[str, str]:
    try:
        return await compare.set_tag(await get_db(), body.date, body.tag)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@router.get("/api/compare")
async def get_compare(metric: str = "laden_bbl", cohorts: str = "", mode: str = "cohort", dates: str = "", group: str = "move",
                      days: int = Query(60, ge=1, le=400), rule: str = "quantile", x: float = Query(2.0, gt=0)) -> dict[str, Any]:
    db = await get_db()
    try:
        if mode == "days":
            return await compare.compare_days(db, metric, dates.split(","))
        if mode != "cohort":
            raise ValueError("mode must be cohort or days")
        return await compare.compare_cohorts(db, metric, cohorts.split(","), group, days, rule, x)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
