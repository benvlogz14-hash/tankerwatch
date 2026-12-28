"""Voice routes for the Terminal assistant; the work happens in :mod:`tankerwatch.voice`.

Mount with ``app.include_router(router)`` before the static files. The POST routes need the header
``X-TankerWatch: 1``: a page on another site cannot send it without a CORS preflight, which this app
never grants, so no other website can start the download or feed audio in.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from . import voice

router = APIRouter()


def own_page_only(x_tankerwatch: str = Header(default="")) -> None:
    if x_tankerwatch != "1":
        raise HTTPException(403, "This can only be used from inside TankerWatch.")


@router.get("/api/voice/status")
async def voice_status() -> dict[str, Any]:
    return voice.status()


@router.post("/api/voice/setup", dependencies=[Depends(own_page_only)])
async def voice_setup() -> dict[str, Any]:
    """Start the model download in the background. Safe to call again: it never starts twice."""
    if not voice.package_installed():
        raise HTTPException(409, voice.NOT_INSTALLED)
    return voice.start_download()


@router.post("/api/voice", dependencies=[Depends(own_page_only)])
async def voice_transcribe(request: Request) -> dict[str, str]:
    """Raw body: 16 kHz mono 16-bit little-endian PCM, up to 15 seconds."""
    audio = bytearray()
    async for chunk in request.stream():  # stop reading as soon as it is too long
        audio += chunk
        if len(audio) > voice.MAX_BYTES:
            raise HTTPException(413, f"That was too long. Keep it under {voice.MAX_SECONDS} seconds.")
    st = voice.status()
    if not st["ready"]:
        raise HTTPException(409, st["message"])
    try:
        return {"text": await voice.transcribe(bytes(audio))}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except voice.VoiceUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
