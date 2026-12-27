"""Tiny in-process async pub/sub bus. Topics: position, static, cargo, aircraft, price, signal, order, fill, status, log."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any, Awaitable, Callable

log = logging.getLogger("tankerwatch.bus")

Handler = Callable[[str, Any], Awaitable[None] | None]


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Handler]] = defaultdict(list)
        self._queues: list[tuple[set[str] | None, asyncio.Queue]] = []

    def subscribe(self, topic: str, handler: Handler) -> Callable[[], None]:
        self._subs[topic].append(handler)

        def unsubscribe() -> None:
            try:
                self._subs[topic].remove(handler)
            except ValueError:
                pass

        return unsubscribe

    def queue(self, topics: set[str] | None = None, maxsize: int = 2000) -> asyncio.Queue:
        """Return an asyncio.Queue receiving (topic, data) tuples. Used by the WebSocket fan-out."""
        q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self._queues.append((topics, q))
        return q

    def drop_queue(self, q: asyncio.Queue) -> None:
        self._queues = [(t, qq) for (t, qq) in self._queues if qq is not q]

    async def publish(self, topic: str, data: Any) -> None:
        for h in list(self._subs.get(topic, ())) + list(self._subs.get("*", ())):
            try:
                r = h(topic, data)
                if asyncio.iscoroutine(r):
                    await r
            except Exception:  # noqa: BLE001
                log.exception("handler failed for topic %s", topic)
        for topics, q in self._queues:
            if topics is None or topic in topics:
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait((topic, data))

    def publish_nowait(self, topic: str, data: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self.publish(topic, data))


bus = EventBus()
