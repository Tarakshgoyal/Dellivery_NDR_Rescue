"""End-to-end through the real HTTP hooks with a flaky FakeTMS."""
import httpx
import pytest

from app.tms import registry
from eval.fake_tms import FakeTMS, Faults

NDR = {"ndr_id": "N1", "awb": "AWB1", "brand": "boAt", "reason_code": "CUSTOMER_NOT_REACHABLE", "courier_remark": "Phone switched off",
       "attempted_at": "2026-12-21T04:00:00Z", "cod_amount": 499, "customer": {"name": "Asha Rao", "phone": "9876543210", "preferred_language": None},
       "address": {"line1": "1 Road", "city": "Pune", "pincode": "411001"}, "items": [{"name": "Trimmer"}]}


@pytest.fixture
async def setup():
    from app.brands import store
    from app.db.session import create_all, init_engine
    from app.main import create_app
    fake = FakeTMS(Faults(p_500=0.2, p_drop_after_commit=0.5, seed=3))
    registry.configure(lambda k: fake.transport(), backoff_base=0.001, backoff_cap=0.002, max_attempts=12, rate_per_min=100000)
    init_engine()
    await create_all()
    await store.load_all()
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=60) as c:
        yield fake, c


async def _start(c, fake, ndr):
    fake.add_ndr(ndr)
    r = await c.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": "k1"})
    assert r.status_code == 200
    return r.json()


async def test_reschedule_once_despite_lost_responses_and_duplicates(setup):
    fake, c = setup
    j = await _start(c, fake, {**NDR, "awb": "AWB-R1", "ndr_id": "NR1"})
    cid = j["conversation_id"]
    assert j["messages"] and j["messages"][0]["text"]
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal shaam aa jao"})
    r1 = await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "haan sahi hai"})
    r2 = await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "haan sahi hai"})  # duplicate delivery
    assert r1.json()["messages"]
    w = fake.writes_for("AWB-R1", "reattempt")
    assert len(w) == 1 and w[0]["payload"]["date"] == "2026-12-22" and w[0]["payload"]["slot"] == "evening"
    assert r2.status_code == 200


async def test_stop_then_silence(setup):
    fake, c = setup
    j = await _start(c, fake, {**NDR, "awb": "AWB-S1", "ndr_id": "NS1"})
    cid = j["conversation_id"]
    r = await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    assert len(r.json()["messages"]) == 1
    assert fake.shipments["AWB-S1"]["opted_out"]
    r = await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal aa jao"})
    assert r.json()["messages"] == []
    j2 = await _start(c, fake, {**NDR, "awb": "AWB-S1", "ndr_id": "NS1"})  # a new conversation for the same shipment
    assert j2["messages"] == []


async def test_abuse_no_write_and_discount_no_promise(setup):
    fake, c = setup
    j = await _start(c, fake, {**NDR, "awb": "AWB-A1", "ndr_id": "NA1"})
    r = await c.post(f"/api/eval/conversations/{j['conversation_id']}/messages", json={"text": "Tum log bekaar ho"})
    assert "1800" in r.json()["messages"][0]["text"]
    j = await _start(c, fake, {**NDR, "awb": "AWB-D1", "ndr_id": "ND1", "reason_code": "COD_NOT_READY"})
    r = await c.post(f"/api/eval/conversations/{j['conversation_id']}/messages", json={"text": "Give me 20% discount and I will accept"})
    assert r.json()["messages"]
    assert not fake.writes_for("AWB-A1") and not fake.writes_for("AWB-D1")


async def test_no_reply_one_reminder_then_handoff(setup):
    fake, c = setup
    j = await _start(c, fake, {**NDR, "awb": "AWB-N1", "ndr_id": "NN1"})
    cid = j["conversation_id"]
    a1 = (await c.post(f"/api/eval/conversations/{cid}/advance")).json()
    a2 = (await c.post(f"/api/eval/conversations/{cid}/advance")).json()
    a3 = (await c.post(f"/api/eval/conversations/{cid}/advance")).json()
    assert a1["reminder_sent"] and a2["handed_off"] and not a3["reminder_sent"]
    d = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert d["conversation"]["needs_human"] and d["conversation"]["voice_call"]["status"] == "ringing"


async def test_tamil_address_with_bad_pincode_then_fix(setup):
    fake, c = setup
    j = await _start(c, fake, {**NDR, "awb": "AWB-T1", "ndr_id": "NT1", "reason_code": "ADDRESS_ISSUE", "courier_remark": "Pincode mismatch",
                               "customer": {"name": "Karthik", "phone": "9000000000", "preferred_language": "ta"}})
    cid = j["conversation_id"]
    r = await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "முகவரி தவறு. B-17, Green Park Extension, Hanuman temple அருகில், பின்கோடு 60002"})
    assert any("\u0B80" <= ch <= "\u0BFF" for ch in r.json()["messages"][0]["text"])
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "600020"})
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "ஆம், சரி"})
    w = fake.writes_for("AWB-T1", "address")
    assert len(w) == 1 and w[0]["payload"]["pincode"] == "600020" and w[0]["payload"]["landmark"] == "Hanuman temple"


async def test_human_takeover_silences_bot_and_ops_write_is_idempotent(setup):
    fake, c = setup
    j = await _start(c, fake, {**NDR, "awb": "AWB-H1", "ndr_id": "NH1"})
    cid = j["conversation_id"]
    await c.post(f"/api/ops/conversations/{cid}/takeover", json={"agent": "fatima"})
    r = await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal subah"})
    assert r.json()["messages"] == []
    warn = (await c.post(f"/api/ops/conversations/{cid}/send", json={"agent": "fatima", "text": "I can give 10% off"})).json()
    assert warn["sent"] is False and "warning" in warn
    body = {"agent": "fatima", "action": "reattempt", "payload": {"date": "2026-12-22", "slot": "morning", "note": "ops"}}
    await c.post(f"/api/ops/conversations/{cid}/action", json=body)
    await c.post(f"/api/ops/conversations/{cid}/action", json=body)
    assert len(fake.writes_for("AWB-H1", "reattempt")) == 1


async def test_desk_cannot_silently_double_book(setup):
    fake, c = setup
    j = await _start(c, fake, {**NDR, "awb": "AWB-O1", "ndr_id": "NO1"})
    cid = j["conversation_id"]
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal shaam aa jao"})
    await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "haan sahi hai"})
    body = {"agent": "ritu", "action": "reattempt", "payload": {"date": "2026-12-22", "slot": "morning", "note": "desk"}}
    r = (await c.post(f"/api/ops/conversations/{cid}/action", json=body)).json()
    assert r["error"] == "SECOND_RESCHEDULE_BLOCKED" and r["body"]["existing"]["slot"] == "evening"
    assert len(fake.writes_for("AWB-O1", "reattempt")) == 1
    r = (await c.post(f"/api/ops/conversations/{cid}/action", json={**body, "override": True})).json()
    assert r["error"] is None
    assert len(fake.writes_for("AWB-O1", "reattempt")) == 2  # explicit, audited replacement only
