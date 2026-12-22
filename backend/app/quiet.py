"""Quiet hours: no proactive outreach (first message, reminder, voice call) at night, IST.

TRAI's commercial-communication rules and plain courtesy both say: don't ping people at 11pm about
a parcel. Customer-initiated turns are always answered; only messages *we* start wait for the window.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .clock import now_ist
from .config import get_settings


def in_quiet_hours(now: datetime | None = None) -> bool:
    st = get_settings()
    if not st.quiet_hours_enabled:
        return False
    h = (now or now_ist()).hour
    s, e = st.quiet_start_hour % 24, st.quiet_end_hour % 24
    if s == e:
        return False
    return (h >= s or h < e) if s > e else (s <= h < e)


def window_opens_at(now: datetime | None = None) -> datetime | None:
    """When proactive outreach may resume (IST), or None if it's allowed now."""
    now = now or now_ist()
    if not in_quiet_hours(now):
        return None
    end = get_settings().quiet_end_hour % 24
    t = now.replace(hour=end, minute=0, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


def status() -> dict:
    st = get_settings()
    opens = window_opens_at()
    return {"enabled": st.quiet_hours_enabled, "start_hour": st.quiet_start_hour, "end_hour": st.quiet_end_hour,
            "active": opens is not None, "resumes_at": opens.isoformat() if opens else None}
