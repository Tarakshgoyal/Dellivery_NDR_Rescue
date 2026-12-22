"""Tiny in-process pub/sub for Server-Sent Events (ops console + customer chat)."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any


class PubSub:
    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def subscribe(self, topic: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._subs[topic].add(q)
        return q

    def unsubscribe(self, topic: str, q: asyncio.Queue) -> None:
        self._subs[topic].discard(q)

    def publish(self, topic: str, data: Any) -> None:
        for q in list(self._subs.get(topic, ())):
            try:
                q.put_nowait(data)
            except asyncio.QueueFull:
                pass


bus = PubSub()
