"""Research routes for the Simulation screen. Include `router` before the static files are mounted at "/".

The sweep routes hand over to `tankerwatch.research.control`, which owns the runs. The others only read what `tankerwatch.research` wrote to <data_dir>/research. The engine may be appending while we read, so a
half-written line or file is normal here and never an error.
"""
from __future__ import annotations

import json
import math
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import settings

router = APIRouter()

BLOCK = 1 << 20
MAX_TAIL = 32 * BLOCK        # most of runs.jsonl one request will read
MAX_KNOWLEDGE = 16 * BLOCK
MAX_BRIEF = 64 * 1024        # the brief is meant to be about 2k tokens
MAX_DEPTH = 12
TIME_KEYS = ("ts", "finished_at", "run_at", "created_at", "time", "timestamp")

_lock = threading.Lock()
_counted: dict[str, Any] = {}


def folder() -> Path:
    return Path(settings.get("app.data_dir")) / "research"


def _clean(v: Any, depth: int = 0) -> Any:
    """Make parsed JSON safe to send: NaN/Infinity become null, broken unicode is replaced, very deep nesting is cut."""
    if isinstance(v, str):
        return v.encode("utf-8", "replace").decode()
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, (dict, list)):
        if depth >= MAX_DEPTH:
            return "..."
        if isinstance(v, list):
            return [_clean(x, depth + 1) for x in v]
        return {_clean(k): _clean(x, depth + 1) for k, x in v.items()}
    return v


def _parse_row(line: bytes) -> Optional[dict[str, Any]]:
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return _clean(row) if isinstance(row, dict) and row else None


def tail_rows(path: Path, limit: int) -> list[dict[str, Any]]:
    """Last `limit` good rows, newest first, reading the file backwards in blocks. Bad lines are skipped."""
    rows: list[dict[str, Any]] = []
    try:
        with path.open("rb") as f:
            pos = f.seek(0, 2)
            stop = max(0, pos - MAX_TAIL)
            rest = b""
            while pos > stop and len(rows) < limit:
                start = max(stop, pos - BLOCK)
                f.seek(start)
                lines = (f.read(pos - start) + rest).split(b"\n")
                pos = start
                rest = lines.pop(0) if pos > 0 else b""   # may continue in the block before
                for line in reversed(lines):
                    if line.strip() and (row := _parse_row(line)) is not None:
                        rows.append(row)
                        if len(rows) == limit:
                            break
    except OSError:
        pass
    return rows


def count_runs(path: Path) -> int:
    """Finished (newline-terminated) lines. Remembers where it got to, so a growing file is not re-read from the start."""
    with _lock:
        try:
            with path.open("rb") as f:
                size = f.seek(0, 2)
                c = _counted
                at, n = 0, 0
                if c.get("path") == str(path) and c["at"] <= size:
                    f.seek(max(0, c["at"] - len(c["mark"])))
                    if f.read(len(c["mark"])) == c["mark"]:   # same file, only longer
                        at, n = c["at"], c["n"]
                f.seek(at)
                while at < size and (block := f.read(min(BLOCK, size - at))):
                    n += block.count(b"\n")
                    at += len(block)
                f.seek(max(0, at - 256))
                _counted.update(path=str(path), at=at, n=n, mark=f.read(min(256, at)))
                return n
        except OSError:
            _counted.clear()
            return 0


def _read_text(path: Path, cap: int) -> Optional[str]:
    try:
        with path.open("rb") as f:
            return f.read(cap).decode("utf-8", "replace")
    except OSError:
        return None


def _mtime(path: Path) -> Optional[str]:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    except (OSError, OverflowError, ValueError):
        return None


@router.get("/api/research/summary")
def research_summary() -> JSONResponse:
    base = folder()
    runs = base / "runs.jsonl"
    knowledge, error = None, None
    text = _read_text(base / "knowledge.json", MAX_KNOWLEDGE + 1)
    if text is not None:
        try:
            knowledge = _clean(json.loads(text)) if len(text) <= MAX_KNOWLEDGE else None
            error = None if len(text) <= MAX_KNOWLEDGE else "knowledge.json is too large to show."
        except (ValueError, RecursionError):
            error = "knowledge.json could not be read. It may be half written; try again in a moment."
    brief = _read_text(base / "BRIEF.md", MAX_BRIEF)
    count = count_runs(runs)
    newest = tail_rows(runs, 1)
    last = next((newest[0][k] for k in TIME_KEYS if newest[0].get(k)), None) if newest else None
    return JSONResponse({
        "empty": not newest and not knowledge and not error and not (brief or "").strip(),
        "run_count": count or len(newest),
        "last_run": last if isinstance(last, (str, int, float)) else (_mtime(runs) if newest else None),
        "knowledge": knowledge, "knowledge_error": error, "knowledge_updated": _mtime(base / "knowledge.json"),
        "brief": brief,
    })


@router.get("/api/research/runs")
def research_runs(limit: int = Query(200, ge=1, le=1000)) -> JSONResponse:
    """Rows exactly as the engine wrote them (minus NaN/Infinity), newest first."""
    rows = tail_rows(folder() / "runs.jsonl", limit)
    return JSONResponse({"runs": rows, "limit": limit})


# ---- sweep controls ----
class Sweep(BaseModel):
    grid: Literal["default", "wide"] = "default"
    runs: int = Field(200, ge=1, le=100_000)
    days: int = Field(120, ge=10, le=5000)
    scenarios: list[Literal["sim", "stress", "bootstrap"]] = Field(["sim"], min_length=1)
    jobs: Optional[int] = Field(None, ge=1, le=64)


class Pause(BaseModel):
    paused: bool


def _control() -> Any:
    try:
        from .research import control
    except ImportError as exc:
        raise HTTPException(404) from exc       # plain "Not Found": the page then says sweeps are not in this version
    return control


@router.post("/api/research/sweep")
async def start_sweep(body: Sweep) -> dict[str, Any]:
    control = _control()
    try:
        sweep_id = control.start_sweep(grid=body.grid, runs=body.runs, days=body.days,
                                       scenarios=",".join(dict.fromkeys(body.scenarios)), jobs=body.jobs)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"sweep_id": sweep_id}


@router.post("/api/research/pause")
async def pause_sweep(body: Pause) -> dict[str, Any]:
    return _control().pause(body.paused)


@router.post("/api/research/stop")
async def stop_sweep() -> dict[str, Any]:
    return _control().stop()


@router.get("/api/research/status")
async def sweep_status() -> dict[str, Any]:
    return _control().status()
