"""Ops hardening and desk features: auth, quiet hours, takeover lock, notes, macros, CSV export,
TMS status sync / drift, chat rate limit."""
from datetime import datetime, timedelta

import httpx
import pytest
import yaml
from sqlalchemy import select

from app import clock
from app.agent import service
from app.api import chat as chat_api
from app.api.ops import MACROS
from app.clock import utcnow
from app.config import get_settings
from app.db.models import Conversation, Event
from app.db.session import sessionmaker
from app.nlu.safety import promise_violation
from app.quiet import in_quiet_hours, window_opens_at
from app.tms import registry
from app.workers import loops
from app.workers.poller import poll_once
from eval.fake_tms import FakeTMS, Faults

IST = clock.IST
NDR = {"ndr_id": "N1", "awb": "AWB1", "brand": "boAt", "reason_code": "CUSTOMER_NOT_REACHABLE", "courier_remark": "Phone switched off",
       "attempted_at": "2026-12-21T04:00:00Z", "cod_amount": 499, "customer": {"name": "Asha Rao", "phone": "9876543210", "preferred_language": None},
       "address": {"line1": "1 Road", "city": "Pune", "pincode": "411001"}, "items": [{"name": "Trimmer"}]}


@pytest.fixture
async def setup():
    from app.brands import store
    from app.db.session import create_all, init_engine
    from app.main import create_app
    fake = FakeTMS(Faults(seed=5))
    registry.configure(lambda k: fake.transport(), backoff_base=0.001, backoff_cap=0.002, max_attempts=8, rate_per_min=100000)
    init_engine()
    await create_all()
    await store.load_all()
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        yield fake, c


async def _start(c, fake, awb, **over):
    fake.add_ndr({**NDR, "awb": awb, "ndr_id": "N-" + awb, **over})
    r = await c.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "k1"})
    assert r.status_code == 200
    return r.json()["conversation_id"]


@pytest.fixture
def ops_token(monkeypatch):
    monkeypatch.setenv("OPS_TOKEN", "s3cret-desk")
    get_settings.cache_clear()
    yield "s3cret-desk"
    monkeypatch.delenv("OPS_TOKEN")
    get_settings.cache_clear()


# ------------------------------------------------------------------ auth
async def test_ops_api_needs_token_when_configured(setup, ops_token):
    fake, c = setup
    assert (await c.get("/api/ops/conversations")).status_code == 401
    assert (await c.get("/api/ops/metrics")).status_code == 401
    assert (await c.get("/api/ops/conversations", headers={"X-Ops-Token": "wrong"})).status_code == 401
    assert (await c.get("/api/ops/conversations", headers={"X-Ops-Token": ops_token})).status_code == 200
    assert (await c.get("/api/ops/metrics", headers={"Authorization": f"Bearer {ops_token}"})).status_code == 200
    assert (await c.get(f"/api/ops/session?token={ops_token}")).json()["auth_required"] is True
    # the graded eval hooks and the public customer chat are not behind the desk token
    cid = await _start(c, fake, "AWB-AUTH")
    r = await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal shaam"})
    assert r.status_code == 200 and r.json()["messages"]


async def test_ops_api_open_without_token(setup):
    _, c = setup
    j = (await c.get("/api/ops/session")).json()
    assert j["ok"] and j["auth_required"] is False


def test_log_scrubber_masks_tokens():
    from app.privacy.vault import scrub
    line = 'GET /api/ops/stream?token=s3cret-desk&x=1 HTTP/1.1'
    assert "s3cret" not in scrub(line) and "token=***" in scrub(line)


# ------------------------------------------------------------------ quiet hours
def test_quiet_hours_window():
    assert in_quiet_hours(datetime(2026, 12, 21, 22, 30, tzinfo=IST))
    assert in_quiet_hours(datetime(2026, 12, 22, 8, 59, tzinfo=IST))
    assert not in_quiet_hours(datetime(2026, 12, 22, 9, 0, tzinfo=IST))
    assert not in_quiet_hours(datetime(2026, 12, 21, 20, 59, tzinfo=IST))
    assert window_opens_at(datetime(2026, 12, 21, 22, 30, tzinfo=IST)) == datetime(2026, 12, 22, 9, 0, tzinfo=IST)
    assert window_opens_at(datetime(2026, 12, 22, 2, 0, tzinfo=IST)) == datetime(2026, 12, 22, 9, 0, tzinfo=IST)
    assert window_opens_at(datetime(2026, 12, 22, 12, 0, tzinfo=IST)) is None


async def test_poller_waits_for_morning(setup):
    clock.freeze(datetime(2026, 12, 21, 23, 0, tzinfo=IST))
    r = await poll_once(max_new=5)
    assert r["skipped"] == "quiet_hours" and r["new_conversations"] == 0


async def _backdate(cid, **fields):
    async with sessionmaker()() as s:
        c = await s.get(Conversation, cid)
        for k, v in fields.items():
            setattr(c, k, v)
        await s.commit()


async def test_reminder_and_voice_call_wait_out_quiet_hours(setup):
    fake, c = setup
    cid = await _start(c, fake, "AWB-QUIET")
    await _backdate(cid, last_outbound_at=utcnow() - timedelta(hours=2))

    clock.freeze(datetime(2026, 12, 21, 22, 0, tzinfo=IST))  # night: no reminder
    await loops.reminder_tick()
    conv, _ = await service.load(cid)
    assert conv.reminder_at is None

    clock.freeze(datetime(2026, 12, 22, 9, 30, tzinfo=IST))  # morning: reminder goes out
    await loops.reminder_tick()
    conv, _ = await service.load(cid)
    assert conv.reminder_at is not None

    await _backdate(cid, reminder_at=utcnow() - timedelta(hours=2))
    clock.freeze(datetime(2026, 12, 22, 21, 30, tzinfo=IST))  # night again: hand off, but hold the call
    await loops.reminder_tick()
    conv, _ = await service.load(cid)
    assert conv.status == "handoff" and conv.needs_human
    assert conv.voice_call["status"] == "scheduled"

    clock.freeze(datetime(2026, 12, 23, 9, 5, tzinfo=IST))  # next morning: the call rings
    await loops.reminder_tick()
    conv, _ = await service.load(cid)
    assert conv.voice_call["status"] == "ringing"


# ------------------------------------------------------------------ desk features
async def test_second_agent_cannot_silently_take_over(setup):
    fake, c = setup
    cid = await _start(c, fake, "AWB-TK")
    assert (await c.post(f"/api/ops/conversations/{cid}/takeover", json={"agent": "priya"})).status_code == 200
    assert (await c.post(f"/api/ops/conversations/{cid}/takeover", json={"agent": "priya"})).status_code == 200  # same agent: fine
    r = await c.post(f"/api/ops/conversations/{cid}/takeover", json={"agent": "rahul"})
    assert r.status_code == 409 and r.json()["detail"]["taken_over_by"] == "priya"
    r = await c.post(f"/api/ops/conversations/{cid}/send", json={"agent": "rahul", "text": "hello"})
    assert r.json()["sent"] is False and "priya" in r.json()["error"]
    r = await c.post(f"/api/ops/conversations/{cid}/takeover", json={"agent": "rahul", "force": True})
    assert r.status_code == 200
    conv = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert conv["conversation"]["taken_over_by"] == "rahul"
    assert any(e["type"] == "human_takeover" and e["data"].get("from") == "priya" for e in conv["timeline"])
    # after hand-back anyone may take over again
    await c.post(f"/api/ops/conversations/{cid}/handback", json={"agent": "rahul"})
    assert (await c.post(f"/api/ops/conversations/{cid}/takeover", json={"agent": "priya"})).status_code == 200


async def test_internal_note_is_on_timeline_not_in_chat(setup):
    fake, c = setup
    cid = await _start(c, fake, "AWB-NOTE")
    assert (await c.post(f"/api/ops/conversations/{cid}/note", json={"agent": "priya", "text": "Called twice, no answer"})).status_code == 200
    conv = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert any(e["type"] == "agent_note" and e["data"]["text"] == "Called twice, no answer" for e in conv["timeline"])
    assert not any("Called twice" in m["text"] for m in conv["messages"])
    assert (await c.post(f"/api/ops/conversations/{cid}/note", json={"agent": "priya", "text": ""})).status_code == 422


def test_every_macro_passes_the_promise_filter():
    macros = yaml.safe_load(MACROS.read_text(encoding="utf-8"))
    assert len(macros) >= 5
    for mid, m in macros.items():
        for lang in ("en", "hinglish", "hi", "ta"):
            assert m.get(lang), f"{mid} missing {lang}"
            assert promise_violation(m[lang]) is None, f"{mid}/{lang}: {promise_violation(m[lang])}"


async def test_macros_filled_in_chat_language(setup):
    fake, c = setup
    cid = await _start(c, fake, "AWB-MAC", customer={"name": "Meena K", "phone": "9876500000", "preferred_language": "ta"})
    j = (await c.get(f"/api/ops/conversations/{cid}/macros?agent=Priya")).json()
    assert j["lang"] == "ta"
    intro = next(m for m in j["macros"] if m["id"] == "intro")
    assert "Meena" in intro["text"] and "Priya" in intro["text"] and "boAt" in intro["text"] and "{" not in intro["text"]


async def test_csv_export_is_minimised(setup):
    fake, c = setup
    cid = await _start(c, fake, "AWB-CSV")
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "tomorrow evening"})
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes"})
    r = await c.get("/api/ops/export.csv?q=AWB-CSV")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    text = r.text.lstrip("\ufeff")
    header, row = text.splitlines()[0], text.splitlines()[1]
    assert header.startswith("conversation_id,awb")
    assert "AWB-CSV" in row and "reattempt_scheduled" in row and "2026-12-22" in row and "evening" in row
    assert "Asha" not in text and "9876543210" not in text and "1 Road" not in text
    assert "98XXXXXX10" in row


# ------------------------------------------------------------------ TMS status sync
def test_drift_rules():
    assert service.drift("reattempt_scheduled", "RTO_CONFIRMED") == "rescued_but_tms_rto"
    assert service.drift("reattempt_scheduled", "NDR") == "reattempt_missing_in_tms"
    assert service.drift("rto_confirmed", "REATTEMPT_SCHEDULED") == "rto_but_tms_reattempt"
    assert service.drift("reattempt_scheduled", "REATTEMPT_SCHEDULED") is None
    assert service.drift("prepaid", "DELIVERED") is None


async def test_status_sync_flags_drift_to_the_desk(setup):
    fake, c = setup
    cid = await _start(c, fake, "AWB-DRIFT")
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal subah"})
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "haan"})
    r = await service.sync_status(cid)
    assert r["drift"] is None and r["status"] == "REATTEMPT_SCHEDULED"

    fake.shipments["AWB-DRIFT"]["status"] = "RTO_CONFIRMED"  # someone RTO'd it outside the bot
    r = await service.sync_status(cid)
    assert r["changed"] and r["drift"] == "rescued_but_tms_rto"
    conv = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert conv["conversation"]["needs_human"] and conv["conversation"]["drift"] == "rescued_but_tms_rto"
    async with sessionmaker()() as s:
        types = [e.type for e in (await s.execute(select(Event).where(Event.conversation_id == cid))).scalars()]
    assert "tms_status_changed" in types and "tms_drift" in types
    assert types.count("tms_drift") == 1
    await service.sync_status(cid)  # re-sync doesn't re-flag
    async with sessionmaker()() as s:
        types = [e.type for e in (await s.execute(select(Event).where(Event.conversation_id == cid))).scalars()]
    assert types.count("tms_drift") == 1
    # a takeover (which re-serialises the context) must not drop the flag
    await c.post(f"/api/ops/conversations/{cid}/takeover", json={"agent": "priya"})
    conv = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert conv["conversation"]["drift"] == "rescued_but_tms_rto" and conv["ctx"]["tms_synced_at"]
    # desk checks it and clears the flag
    assert (await c.post(f"/api/ops/conversations/{cid}/ack", json={"agent": "priya", "text": "courier confirmed RTO"})).status_code == 200
    conv = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert not conv["conversation"]["needs_human"] and conv["conversation"]["drift"] is None
    assert any(e["type"] == "desk_ack" for e in conv["timeline"])


async def test_delivered_after_rescue_counts_in_metrics(setup):
    fake, c = setup
    cid = await _start(c, fake, "AWB-DLV")
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "day after tomorrow afternoon"})
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes correct"})
    fake.shipments["AWB-DLV"]["status"] = "DELIVERED"
    r = await service.sync_status(cid)
    assert r["changed"] and r["drift"] is None
    m = (await c.get("/api/ops/metrics")).json()["totals"]
    assert m["delivered_after_rescue"] >= 1 and m["reattempt_success_pct"] is not None


# ------------------------------------------------------------------ chat rate limit
def test_chat_rate_limit_window():
    tok = "rate-test"
    chat_api._recent.pop(tok, None)
    assert all(chat_api._rate_ok(tok, now=100.0 + i) for i in range(chat_api.CHAT_MAX_PER_MIN))
    assert not chat_api._rate_ok(tok, now=130.0)
    assert chat_api._rate_ok(tok, now=161.0)  # oldest message aged out
