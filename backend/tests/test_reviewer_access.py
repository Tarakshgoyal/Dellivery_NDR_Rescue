"""One-click reviewer access for a graded demo deploy: no need to hand out OPS_TOKEN."""
import pytest

from app.config import get_settings
from tests.test_features import setup  # noqa: F401 - fixture reuse


@pytest.fixture
def desk(monkeypatch):
    def _set(reviewer: bool):
        monkeypatch.setenv("OPS_TOKEN", "s3cret-desk")
        monkeypatch.setenv("REVIEWER_ACCESS", "true" if reviewer else "false")
        get_settings.cache_clear()
    yield _set
    monkeypatch.delenv("OPS_TOKEN", raising=False)
    monkeypatch.delenv("REVIEWER_ACCESS", raising=False)
    get_settings.cache_clear()


async def test_reviewer_button_gives_console_access(setup, desk):  # noqa: F811
    _, c = setup
    desk(True)
    assert (await c.get("/api/auth/info")).json() == {"auth_required": True, "reviewer_access": True}
    assert (await c.get("/api/ops/conversations")).status_code == 401
    tok = (await c.post("/api/auth/reviewer")).json()["token"]
    assert "s3cret-desk" not in tok  # the admin token is never handed out
    assert (await c.get("/api/ops/conversations", headers={"X-Ops-Token": tok})).status_code == 200
    assert (await c.get("/api/ops/metrics", headers={"X-Ops-Token": tok})).status_code == 200


async def test_reviewer_access_off_by_default(setup, desk):  # noqa: F811
    _, c = setup
    desk(False)
    assert (await c.get("/api/auth/info")).json()["reviewer_access"] is False
    assert (await c.post("/api/auth/reviewer")).status_code == 404
    desk(True)
    tok = (await c.post("/api/auth/reviewer")).json()["token"]
    desk(False)  # switching it off revokes reviewer tokens already issued
    assert (await c.get("/api/ops/conversations", headers={"X-Ops-Token": tok})).status_code == 401


async def test_healthz_reports_database(setup):  # noqa: F811
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        plain = await c.get("/healthz")
        r = await c.get("/healthz?db=1")
    assert plain.json()["ok"] is True and "db" not in plain.json()  # uptime pings leave the database asleep
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["db"] is True and r.json()["db_engine"] == "sqlite"
