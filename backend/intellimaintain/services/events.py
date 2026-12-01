"""Thread-safe publish/subscribe bus that feeds WebSocket clients.

The ingestion pipeline runs in worker threads; FastAPI WebSockets live on the asyncio
event loop. `publish()` may be called from any thread.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from datetime import datetime
from typing import Any

log = logging.getLogger("events")


def _default(o: Any):
    if isinstance(o, datetime):
        return o.isoformat() + "Z"
    if hasattr(o, "item"):
        return o.item()
    return str(o)


class EventBus:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue] = set()
        self._lock = threading.Lock()

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish(self, event_type: str, data: dict) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        message = json.dumps({"type": event_type, "ts": time.time(), "data": data}, default=_default)
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            self._loop.call_soon_threadsafe(self._put, q, message)

    @staticmethod
    def _put(q: asyncio.Queue, message: str) -> None:
        if q.full():  # slow browser tab: drop oldest
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        q.put_nowait(message)


bus = EventBus()
