"""REST routes for the Markets screen. In api.py: `app.include_router(api_markets.router)` before the static mount."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .analytics import markets
from .db import get_db

router = APIRouter()


class WatchlistBody(BaseModel):
    symbols: list[str]


@router.get("/api/markets/watchlist")
async def get_watchlist() -> list[dict[str, Any]]:
    db = await get_db()
    await markets.ensure_simulated(db)
    return await markets.quotes(db)


@router.put("/api/markets/watchlist")
async def put_watchlist(body: WatchlistBody) -> list[dict[str, Any]]:
    try:
        markets.set_watchlist(body.symbols)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    return await get_watchlist()


@router.get("/api/markets/prices")
async def get_prices(symbol: str = markets.OIL, range: str = "3m") -> dict[str, Any]:  # noqa: A002
    """Chart bars and signal bands. The raw price history stays at main's own `/api/prices`."""
    db = await get_db()
    try:
        symbol = markets.normalize_symbols([symbol])[0]
        await markets.ensure_simulated(db, [symbol])
        return await markets.price_range(db, symbol, range)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
