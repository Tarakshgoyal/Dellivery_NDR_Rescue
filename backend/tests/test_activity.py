"""Background loops must not keep a serverless database awake when nobody is using the app."""
import pytest

from app import activity
from app.config import get_settings


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setenv("POLLER_ENABLED", "false")
    monkeypatch.setenv("REMINDER_AFTER_S", "1800")
    monkeypatch.setenv("HANDOFF_AFTER_S", "1800")
    get_settings.cache_clear()
    monkeypatch.setattr(activity, "_started", 0.0)
    monkeypatch.setattr(activity, "_last", 0.0)
    yield monkeypatch
    get_settings.cache_clear()


def test_awake_until_reminder_and_handoff_are_done(clock):
    assert activity.loops_awake(3600 + 300)
    assert not activity.loops_awake(3600 + 700)


def test_idle_app_wakes_once_an_hour(clock):
    day = [t for t in range(7200, 7200 + 86400, 15) if activity.loops_awake(t)]
    assert len(day) * 15 == 24 * activity.IDLE_WINDOW_S


def test_poller_keeps_loops_running(clock):
    clock.setenv("POLLER_ENABLED", "true")
    get_settings.cache_clear()
    assert activity.loops_awake(50_000)


def test_health_pings_are_not_activity(clock):
    activity.touch("/healthz")
    activity.touch("/")
    assert activity._last == 0.0
    activity.touch("/api/ops/session")
    assert activity._last > 0.0
