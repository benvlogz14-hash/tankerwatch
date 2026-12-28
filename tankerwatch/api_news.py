"""Route behind the News screen. Include `router` in the app before the static files are mounted at "/"."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

from .config import settings
from .db import get_db
from .ingest import news
from .models import read_cap, realnow_capped

router = APIRouter()


@router.get("/api/news")
async def get_news(hours: float = Query(48, gt=0, le=24 * news.KEEP_DAYS), topic: Optional[str] = None,
                   q: str = Query("", max_length=100)) -> dict[str, Any]:
    """Newest first. `stale` is true when no source has answered for over two polls, so callers can refuse to rely on it.

    During a replay (or whenever the app clock is behind the wall clock) everything is read as of the capped clock:
    no story after `clock`, `checked` never later than `clock`, and `stale` judged against it (docs/REPLAY.md)."""
    if topic is not None and topic not in news.TOPICS:
        raise HTTPException(422, f"topic must be one of {', '.join(news.TOPICS)}")
    db = await get_db()
    stories = await news.recent(db, hours, topic, q)
    now, cap = realnow_capped(), read_cap()
    checked = await db.get_kv("news:checked")
    if checked and datetime.fromisoformat(checked) > now:   # the connector's wall-clock stamp: show it as of the (replay) clock
        checked = now.isoformat(timespec="seconds")
    age = (now - datetime.fromisoformat(checked)).total_seconds() if checked else None
    poll = max(300.0, float(settings.get("connectors.news.poll_seconds", 900) or 900))
    return {"stories": stories, "topics": list(news.TOPICS), "checked": checked, "stale": age is None or age > 2 * poll + 60,
            "clock": cap.isoformat(timespec="seconds"), "replay": news.replay_active(),
            "enabled": settings.data_mode != "simulation" and bool(settings.get("connectors.news.enabled", True)),
            "data_mode": settings.data_mode,
            "lean": {"up": sum(s["lean"] > 0 for s in stories), "down": sum(s["lean"] < 0 for s in stories),
                     "unclear": sum(s["lean"] == 0 for s in stories)}}
