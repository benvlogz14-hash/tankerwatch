"""Connector base class: lifecycle, status, exponential backoff. All connectors inherit from this."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from ..bus import bus
from ..config import redact_secrets, settings
from ..models import ConnectorKind, ConnectorStatus, utcnow

log = logging.getLogger("tankerwatch.ingest")


def why(e: BaseException, limit: int = 160) -> str:
    """A failure in words a founder can read: the exception's message (secrets redacted, cut to ``limit``),
    falling back to the class name only when there is no message ("RuntimeError: adsblol: RuntimeError" told nobody anything)."""
    text = " ".join(redact_secrets(str(e)).split())
    if not text:
        return type(e).__name__
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Connector:
    """Subclass and implement `async def run(self)`. `run` should loop until `self._stop.is_set()`.
    Raise to trigger backoff+retry; call `self.mark_live()` on each good message."""

    name: str = "connector"
    kind: ConnectorKind = "ais"
    requires_key: bool = False
    key_names: tuple[str, ...] = ()
    monthly_cost_usd: float = 0.0
    max_backoff: float = 300.0

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self.status = ConnectorStatus(name=self.name, kind=self.kind, requires_key=self.requires_key,
                                      key_present=self.key_present(), monthly_cost_usd=self.monthly_cost_usd)

    # --- helpers ---
    def key_present(self) -> bool:
        return (not self.requires_key) or settings.has_key(*self.key_names)

    def enabled(self) -> bool:
        return bool(settings.get(f"connectors.{self.name}.enabled", True))

    async def _set(self, state: str, detail: str = "") -> None:
        self.status.state = state  # type: ignore[assignment]
        self.status.detail = detail
        self.status.key_present = self.key_present()
        await bus.publish("status", self.status)

    def mark_live(self, n: int = 1) -> None:
        self.status.messages += n
        self.status.last_message_at = utcnow()
        if self.status.state != "live":
            self.status.state = "live"
            self.status.detail = "receiving data"
            bus.publish_nowait("status", self.status)

    # --- lifecycle ---
    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        if not self.enabled():
            await self._set("disabled", "disabled in config")
            return
        if not self.key_present():
            await self._set("disabled", f"missing API key: {', '.join(self.key_names)}")
            return
        self._task = asyncio.create_task(self._supervise(), name=f"connector:{self.name}")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
        await self._set("idle", "stopped")

    #: Initial retry delay (seconds); doubles on consecutive failures up to ``max_backoff``.
    initial_backoff: float = 2.0
    #: Delay (seconds) applied after the most recent failure (diagnostics / tests).
    current_backoff: float = 0.0

    async def _supervise(self) -> None:
        backoff = self.initial_backoff
        while not self._stop.is_set():
            messages_before = self.status.messages
            try:
                await self._set("connecting", "connecting…")
                await self.run()
                if self._stop.is_set():
                    break
                backoff = self.initial_backoff
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                # A session that delivered data was healthy: a drop after hours of streaming is a fresh
                # incident and retries quickly.  Only *consecutive* failures without any message double
                # the delay (streaming connectors exit solely by raising, so "run() returned" is no signal).
                if self.status.messages > messages_before:
                    backoff = self.initial_backoff
                self.current_backoff = backoff
                detail = why(e) if isinstance(e, RuntimeError) else redact_secrets(f"{type(e).__name__}: {why(e)}")
                log.warning("%s failed: %s (retry in %.0fs)", self.name, detail, backoff)
                await self._set("degraded" if self.status.messages else "error", f"{detail} — retry in {backoff:.0f}s")
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(backoff * 2, self.max_backoff)

    async def run(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    async def test(self) -> tuple[bool, str]:
        """One-shot connectivity/key test used by the Connectors screen. Override."""
        return (self.key_present(), "key present" if self.key_present() else "missing key")
