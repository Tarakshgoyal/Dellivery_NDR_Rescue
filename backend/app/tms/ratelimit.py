"""Per-API-key rate limiter for the TMS (hard limit 30 req/min, 429 + Retry-After).

Sliding 60 s window so we never exceed `rate` calls in any minute. Interactive calls
(priority 0/1: live conversation writes and reads) may use the whole window; background
calls (priority 2: polling) leave `reserve` slots free so a big NDR scan never starves a
customer conversation. A 429 pauses the whole key until Retry-After has passed.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque


class RateLimitTimeout(Exception):
    pass


class SlidingWindowLimiter:
    def __init__(self, rate: int = 28, window_s: float = 60.0, reserve: int = 6, clock=time.monotonic):
        self.rate = rate
        self.window = window_s
        self.reserve = min(reserve, max(rate - 1, 0))
        self._calls: deque[float] = deque()
        self._paused_until = 0.0
        self._lock = asyncio.Lock()
        self._clock = clock
        self.total_waited_s = 0.0
        self.throttled_429 = 0

    def _prune(self, now: float) -> None:
        while self._calls and now - self._calls[0] >= self.window:
            self._calls.popleft()

    def pause(self, seconds: float) -> None:
        self.throttled_429 += 1
        self._paused_until = max(self._paused_until, self._clock() + max(seconds, 0.5))

    def snapshot(self) -> dict:
        now = self._clock()
        self._prune(now)
        return {
            "used_in_window": len(self._calls),
            "rate": self.rate,
            "paused_for_s": round(max(0.0, self._paused_until - now), 2),
            "throttled_429": self.throttled_429,
            "total_waited_s": round(self.total_waited_s, 2),
        }

    async def acquire(self, priority: int = 1, deadline: float | None = None) -> None:
        limit = self.rate if priority < 2 else self.rate - self.reserve
        while True:
            async with self._lock:
                now = self._clock()
                self._prune(now)
                wait = 0.0
                if now < self._paused_until:
                    wait = self._paused_until - now
                elif len(self._calls) >= limit:
                    wait = self.window - (now - self._calls[0]) + 0.01
                else:
                    self._calls.append(now)
                    return
            if deadline is not None and self._clock() + wait > deadline:
                raise RateLimitTimeout(f"rate-limit wait {wait:.1f}s exceeds deadline")
            self.total_waited_s += wait
            await asyncio.sleep(min(wait, 5.0))
