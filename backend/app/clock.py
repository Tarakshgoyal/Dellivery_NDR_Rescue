"""Single source of 'now' so tests and the eval harness can freeze time (IST is the business timezone)."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
_frozen: datetime | None = None


def freeze(dt: datetime | None) -> None:
    global _frozen
    _frozen = dt.astimezone(IST) if dt else None


def now_ist() -> datetime:
    if _frozen is not None:
        return _frozen
    from .config import get_settings

    fx = get_settings().fixed_now_ist
    if fx:
        return datetime.fromisoformat(fx).astimezone(IST)
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()


def utcnow() -> datetime:
    """Wall-clock UTC for timestamps (never frozen, so timers keep working in tests)."""
    return datetime.now(UTC)


# Slot windows (IST hour of start, hour of end). A same-day slot can only be booked before it starts:
# the courier has to plan the run, and a 21:00 "today evening (4-8pm)" booking is a guaranteed miss.
SLOT_HOURS: dict[str, tuple[int, int]] = {"morning": (9, 12), "afternoon": (12, 16), "evening": (16, 20)}
SLOT_ORDER = ["morning", "afternoon", "evening"]


def open_slots(d: date, now: datetime | None = None) -> list[str]:
    """Slots still bookable on day `d`: all of them for a future day, only not-yet-started ones today."""
    now = now or now_ist()
    if d < now.date():
        return []
    if d > now.date():
        return list(SLOT_ORDER)
    return [s for s in SLOT_ORDER if now.hour < SLOT_HOURS[s][0]]


def valid_reattempt_dates() -> list[date]:
    """Today .. +3 days (IST), never Sunday, and today only while a slot is still open."""
    now = now_ist()
    t = now.date()
    days = [t + timedelta(days=i) for i in range(4) if (t + timedelta(days=i)).weekday() != 6]
    return [d for d in days if open_slots(d, now)]
