"""Optional AI analyst: turns the latest signal + fleet stats into a short written desk note via the Claude API.

Disabled unless `connectors.ai_analyst.enabled` is true and `keys.anthropic` is set. Budget-capped by
`connectors.ai_analyst.max_notes_per_day`. Never required for the app to run.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any

from ..bus import bus
from ..config import settings
from ..ingest.base import Connector
from ..models import utcnow

log = logging.getLogger("tankerwatch.ai")

SYSTEM = (
    "You are the desk analyst for TankerWatch, a tool that estimates crude oil cargo on tankers from AIS draught "
    "and speed and turns fleet statistics into a daily oil-supply signal. Write a short, plain-English desk note "
    "(120-180 words) for two traders: what the data says, the single biggest driver, what would change your mind, "
    "and one risk in the data itself (stale draught reports, satellite gaps, port polygon errors). Do not give "
    "investment advice or guarantees; state uncertainty plainly. No headings, no bullet lists."
)


class AIAnalystConnector(Connector):
    name = "ai_analyst"
    kind = "ai"
    requires_key = True
    key_names = ("anthropic",)
    monthly_cost_usd = 15.0  # estimate: ~30 notes/day × ~1.5k tokens on claude-opus-5-6

    def __init__(self) -> None:
        super().__init__()
        self.notes: list[dict[str, Any]] = []
        self._day = None
        self._count_today = 0

    def _client(self):
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("pip install anthropic") from e
        return anthropic.AsyncAnthropic(api_key=settings.key("anthropic"))

    async def write_note(self, signal: dict[str, Any], fleet: dict[str, Any]) -> str:
        today = utcnow().date()
        if self._day != today:
            self._day, self._count_today = today, 0
        cap = int(settings.get("connectors.ai_analyst.max_notes_per_day", 30))
        if self._count_today >= cap:
            raise RuntimeError(f"daily note cap reached ({cap})")
        client = self._client()
        model = settings.get("connectors.ai_analyst.model", "claude-opus-5-6")
        payload = json.dumps({"signal": signal, "fleet": fleet}, default=str, sort_keys=True)[:12000]
        resp = await client.beta.messages.create(
            model=model,
            max_tokens=2000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low"},
            system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": f"Latest TankerWatch data (JSON):\n{payload}\n\nWrite the desk note."}],
        )
        self._count_today += 1
        if resp.stop_reason == "refusal":
            raise RuntimeError("model declined to write the note")
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        note = {"ts": utcnow().isoformat(), "model": resp.model, "text": text,
                "usage": {"in": resp.usage.input_tokens, "out": resp.usage.output_tokens}}
        self.notes.append(note)
        self.notes = self.notes[-50:]
        self.mark_live()
        await bus.publish("log", {"ts": note["ts"], "level": "info", "source": "ai", "text": "desk note written"})
        return text

    async def run(self) -> None:
        """Write one note per new signal (bus topic 'signal'), at most one per 30 minutes."""
        q = bus.queue({"signal"})
        last = utcnow() - timedelta(hours=1)
        try:
            await self._set("live", "waiting for signals")
            while not self._stop.is_set():
                topic, sig = await q.get()
                if utcnow() - last < timedelta(minutes=30):
                    continue
                from ..db import get_db
                try:
                    from .cargo import summary as cargo_summary
                    fleet = await cargo_summary(await get_db())
                except Exception:  # noqa: BLE001
                    fleet = {}
                try:
                    await self.write_note(sig.model_dump(mode="json") if hasattr(sig, "model_dump") else dict(sig), fleet)
                    last = utcnow()
                except Exception as e:  # noqa: BLE001
                    log.warning("ai note failed: %s", e)
                    await self._set("degraded", str(e)[:120])
        finally:
            bus.drop_queue(q)

    async def test(self) -> tuple[bool, str]:
        if not self.key_present():
            return False, "missing Anthropic API key"
        try:
            client = self._client()
            m = await client.models.retrieve(settings.get("connectors.ai_analyst.model", "claude-opus-5-6"))
            return True, f"ok: {m.id}"
        except Exception as e:  # noqa: BLE001
            return False, f"{type(e).__name__}: {e}"


CONNECTOR_CLASS = AIAnalystConnector
