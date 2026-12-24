"""Lets a serverless Postgres (Neon) sleep when nobody is using the app.

The background loops query the database every few seconds, which would keep it running all month and
use up a free compute quota. They run at full speed while anyone is active and for long enough after
to send the reminder and hand off; then they wake together for a short window once an hour.
"""
from __future__ import annotations

import time

from .config import get_settings

IDLE_PERIOD_S = 3600.0  # one catch-up window per hour (e.g. reminders held back by quiet hours)
IDLE_WINDOW_S = 90.0  # longer than the slowest loop interval, so every loop runs in it

_started = _last = time.monotonic()


def touch(path: str) -> None:
    global _last
    if path.startswith("/api/"):  # uptime pings, health checks and stray crawlers are not activity
        _last = time.monotonic()


class ActivityMiddleware:
    """Plain ASGI (not BaseHTTPMiddleware) so live event streams pass through untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            touch(scope["path"])
        await self.app(scope, receive, send)


def loops_awake(now: float | None = None) -> bool:
    st = get_settings()
    if st.poller_enabled:  # a real pilot: new NDRs arrive without any request, so never slow down
        return True
    now = time.monotonic() if now is None else now
    grace = st.reminder_after_s + st.handoff_after_s + 600
    return now - _last < grace or (now - _started) % IDLE_PERIOD_S < IDLE_WINDOW_S
