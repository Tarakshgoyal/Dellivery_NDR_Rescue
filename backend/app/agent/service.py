"""Conversation service: glue between the agent, the DB (timeline, outbox) and the TMS.

Every customer turn runs under a per-conversation lock, so duplicate or concurrent deliveries
of the same message can't race into two writes. TMS writes go through the outbox: the row
(with its deterministic idempotency key) is committed BEFORE the HTTP call, and a write whose
key already succeeded is never sent again.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..brands import store as brand_store
from ..channels import telegram
from ..clock import utcnow
from ..config import get_settings
from ..db.models import Conversation, Event, LLMCall, Message, OptOut, OutboxWrite
from ..db.models import Shipment as ShipmentRow
from ..db.session import sessionmaker
from ..llm.router import get_router
from ..nlu.intents import NLUResult
from ..nlu.safety import promise_violation
from ..pubsub import bus
from ..tms.client import TMSError
from ..tms.idempotency import idempotency_key, tenant_of
from ..tms.registry import get_tms
from .orchestrator import Agent, Ctx, Shipment, WriteOutcome

log = logging.getLogger("app.service")
_locks: dict[str, asyncio.Lock] = {}


def _lock(cid: str) -> asyncio.Lock:
    lk = _locks.get(cid)
    if lk is None:
        lk = _locks[cid] = asyncio.Lock()
    return lk


class NotFound(Exception):
    pass


class TakenOver(Exception):
    """Another desk agent already owns this conversation."""

    def __init__(self, owner: str):
        super().__init__(owner)
        self.owner = owner


def ship_from_row(row: ShipmentRow) -> Shipment:
    raw = dict(row.raw or {})
    if not raw:
        raw = {"awb": row.awb, "ndr_id": row.ndr_id, "brand": row.brand, "reason_code": row.reason_code, "courier_remark": row.courier_remark,
               "cod_amount": row.cod_amount, "customer": {"name": row.customer_name, "preferred_language": row.preferred_language},
               "address": row.address, "items": row.items}
    return Shipment.from_ndr(raw)


async def record_event(tenant: str, awb: str, conversation_id: str | None, type_: str, data: dict | None = None) -> None:
    async with sessionmaker()() as s:
        s.add(Event(tenant=tenant, awb=awb, conversation_id=conversation_id, type=type_, data=data or {}))
        await s.commit()
    bus.publish("ops", {"kind": "event", "conversation_id": conversation_id, "awb": awb, "type": type_})


class ConvTools:
    """Agent-facing tools bound to one conversation."""

    def __init__(self, conv: Conversation, ship: ShipmentRow):
        self.conv = conv
        self.ship = ship
        self.tms = get_tms(conv.tms_key or None)
        self.last_text = ""

    async def check_pincode(self, pin: str) -> dict:
        return await self.tms.pincode(pin)

    async def record(self, type_: str, data: dict) -> None:
        if type_ == "nlu" and data.get("tier") == "rules":
            get_router().record_rules(self.last_text, data.get("intent", "unknown"))
        await record_event(self.conv.tenant, self.conv.awb, self.conv.id, type_, data)

    async def classify_fallback(self, text: str, ctx: Ctx, nlu: NLUResult) -> NLUResult | None:
        router = get_router()
        addr = self.ship.address or {}
        return await router.classify(text, nlu, context={"reason": ctx.reason, "state": ctx.state, "asked": ctx.asked},
                                     names=[self.ship.customer_name], address_parts=[addr.get("line1", ""), addr.get("landmark", "")],
                                     conversation_id=self.conv.id)

    async def write(self, action: str, payload: dict) -> WriteOutcome:
        return await execute_write(self.conv.tenant, self.conv.tms_key, self.conv.awb, self.ship.ndr_id, action, payload, self.conv.id)


async def execute_write(tenant: str, tms_key: str, awb: str, ndr_id: str, action: str, payload: dict, conversation_id: str | None,
                        source: str = "bot", override: bool = False) -> WriteOutcome:
    key = idempotency_key(tenant, ndr_id, action, payload)
    sm = sessionmaker()
    async with sm() as s:
        row = (await s.execute(select(OutboxWrite).where(OutboxWrite.idem_key == key))).scalar_one_or_none()
        if row and row.status in ("succeeded", "verified_after_loss"):
            await record_event(tenant, awb, conversation_id, "tms_write_deduped", {"action": action, "idem_key": key})
            return WriteOutcome(True, row.status, row.response, None)
        if row is None:
            # guard: never a second, different reschedule for the same NDR
            if action == "reattempt":
                other = (await s.execute(select(OutboxWrite).where(
                    OutboxWrite.tenant == tenant, OutboxWrite.ndr_id == ndr_id, OutboxWrite.action == "reattempt",
                    OutboxWrite.status.in_(("succeeded", "verified_after_loss", "unknown", "pending"))).order_by(OutboxWrite.id.desc()))).scalars().first()
                # bots never rebook; a desk agent must explicitly confirm replacing the existing booking
                if other is not None and other.payload != payload and not override:
                    await record_event(tenant, awb, conversation_id, "tms_write_blocked",
                                       {"action": action, "reason": "second_reschedule", "existing": other.payload, "by": source})
                    return WriteOutcome(False, "failed_business", {"existing": other.payload}, "SECOND_RESCHEDULE_BLOCKED")
            row = OutboxWrite(tenant=tenant, tms_key=tms_key, awb=awb, ndr_id=ndr_id, conversation_id=conversation_id, action=action,
                              payload=payload, idem_key=key, status="pending")
            s.add(row)
            try:
                await s.commit()
            except IntegrityError:
                await s.rollback()
                row = (await s.execute(select(OutboxWrite).where(OutboxWrite.idem_key == key))).scalar_one()
        await record_event(tenant, awb, conversation_id, "tms_write_attempt", {"action": action, "payload": payload, "idem_key": key, "by": source})
        budget = get_settings().tms_write_budget_s
        try:
            res = await get_tms(tms_key or None).write(action, awb, payload, key, budget_s=budget)
        except Exception as e:  # noqa: BLE001 - never let a client bug lose the outbox row
            log.exception("write crashed")
            row.status, row.log = "unknown", (row.log or []) + [f"crash: {type(e).__name__}"]
            await s.commit()
            return WriteOutcome(False, "unknown", None, None)
        row.status = res.status
        row.attempts = (row.attempts or 0) + res.attempts
        row.error_code = res.error_code
        row.log = (row.log or []) + res.log
        row.response = res.body if isinstance(res.body, dict) else {"body": res.body}
        await s.commit()
    etype = {"succeeded": "tms_write_succeeded", "verified_after_loss": "tms_write_verified_after_loss",
             "failed_business": "tms_write_failed", "unknown": "tms_write_unknown"}[res.status]
    await record_event(tenant, awb, conversation_id, etype, {"action": action, "attempts": res.attempts, "error": res.error_code, "log": res.log[-4:]})
    if res.ok:
        await _apply_tms_effect(tenant, awb, action, res.body)
    return WriteOutcome(res.ok, res.status, res.body, res.error_code)


async def _apply_tms_effect(tenant: str, awb: str, action: str, body: Any) -> None:
    async with sessionmaker()() as s:
        row = (await s.execute(select(ShipmentRow).where(ShipmentRow.tenant == tenant, ShipmentRow.awb == awb))).scalar_one_or_none()
        if not row:
            return
        if isinstance(body, dict) and body.get("status"):
            row.tms_status = body["status"]
        if action == "opt-out":
            row.opted_out = True
            if not (await s.execute(select(OptOut).where(OptOut.tenant == tenant, OptOut.awb == awb))).scalar_one_or_none():
                s.add(OptOut(tenant=tenant, awb=awb, phone_hash=hashlib.sha256((row.phone or "").encode()).hexdigest()))
        await s.commit()


# ---------------------------------------------------------------------------
async def upsert_shipment(tenant: str, ndr: dict) -> ShipmentRow:
    async with sessionmaker()() as s:
        row = (await s.execute(select(ShipmentRow).where(ShipmentRow.tenant == tenant, ShipmentRow.awb == ndr["awb"]))).scalar_one_or_none()
        cust = ndr.get("customer") or {}
        fields = dict(ndr_id=ndr.get("ndr_id") or ndr["awb"], brand=ndr.get("brand") or "", reason_code=ndr.get("reason_code") or "",
                      courier_remark=ndr.get("courier_remark"), attempt_no=int(ndr.get("attempt_no") or 1), attempted_at=ndr.get("attempted_at"),
                      cod_amount=ndr.get("cod_amount"), customer_name=cust.get("name") or "", phone=str(cust.get("phone") or ""),
                      preferred_language=cust.get("preferred_language"), address=ndr.get("address") or {}, items=ndr.get("items") or [], raw=ndr)
        if row is None:
            row = ShipmentRow(tenant=tenant, awb=ndr["awb"], **fields)
            s.add(row)
            try:
                await s.commit()
            except IntegrityError:
                await s.rollback()
                row = (await s.execute(select(ShipmentRow).where(ShipmentRow.tenant == tenant, ShipmentRow.awb == ndr["awb"]))).scalar_one()
        else:
            if row.ndr_id != fields["ndr_id"]:
                for k, v in fields.items():
                    setattr(row, k, v)
            await s.commit()
        await s.refresh(row)
        return row


async def is_opted_out(tenant: str, awb: str) -> bool:
    async with sessionmaker()() as s:
        return (await s.execute(select(OptOut).where(OptOut.tenant == tenant, OptOut.awb == awb))).scalar_one_or_none() is not None


async def _persist_messages(conv_id: str, sender: str, direction: str, texts: list[str], lang: str | None, meta: dict | None = None) -> None:
    if not texts:
        return
    async with sessionmaker()() as s:
        for t in texts:
            s.add(Message(conversation_id=conv_id, direction=direction, sender=sender, text=t, lang=lang, meta=meta or {}))
        await s.commit()
    for t in texts:
        bus.publish(f"conv:{conv_id}", {"kind": "message", "sender": sender, "direction": direction, "text": t})
    if direction == "out":
        try:
            await telegram.deliver(conv_id, texts)
        except Exception:  # noqa: BLE001 - a Telegram outage must never break a turn or a TMS write
            log.exception("telegram delivery failed")


def _sync_conv(conv: Conversation, ctx: Ctx) -> None:
    conv.ctx = ctx.to_dict()
    conv.status = ctx.state
    conv.mode = ctx.mode
    conv.lang = ctx.lang
    conv.outcome = ctx.outcome
    conv.needs_human = bool(ctx.needs_human)
    if ctx.state in ("resolved", "opted_out", "closed_abuse") and conv.resolved_at is None:
        conv.resolved_at = utcnow()


async def start_conversation(api_key: str | None, awb: str, *, source: str = "live", ndr: dict | None = None, channel: str = "webchat") -> tuple[Conversation, list[str]]:
    s_ = get_settings()
    key = api_key or s_.tms_api_key
    tenant = tenant_of(key)
    if ndr is None:
        try:
            ndr = await get_tms(key).get_ndr(awb)
        except TMSError as e:
            raise NotFound(f"could not read NDR for {awb}: {e}") from e
    if not ndr:
        raise NotFound(f"no NDR for {awb}")
    row = await upsert_shipment(tenant, ndr)
    ship = ship_from_row(row)
    brand = brand_store.get(ship.brand)
    agent = Agent(_NullTools(), brand)
    ctx = Ctx()
    opted = row.opted_out or await is_opted_out(tenant, awb)
    msgs: list[str] = []
    if opted:
        ctx.state, ctx.outcome, ctx.reason = "opted_out", "opted_out", ship.reason_code
    else:
        msgs = await agent.open(ship, ctx)
    async with sessionmaker()() as s:
        conv = Conversation(shipment_id=row.id, tenant=tenant, tms_key=key, awb=awb, brand=ship.brand, reason_code=ship.reason_code,
                            source=source, channel=channel, status=ctx.state, lang=ctx.lang, ctx=ctx.to_dict(),
                            last_outbound_at=utcnow() if msgs else None, outcome=ctx.outcome)
        s.add(conv)
        await s.commit()
        await s.refresh(conv)
    await record_event(tenant, awb, conv.id, "conversation_started", {"source": source, "lang": ctx.lang, "reason": ship.reason_code, "opted_out": opted})
    await _persist_messages(conv.id, "bot", "out", msgs, ctx.lang, {"template": f"open.{ship.reason_code}"})
    bus.publish("ops", {"kind": "conversation", "conversation_id": conv.id})
    return conv, msgs


class _NullTools:
    async def check_pincode(self, pin):  # pragma: no cover
        return {"valid": True, "serviceable": True}

    async def write(self, action, payload):  # pragma: no cover
        return WriteOutcome(False, "unknown")

    async def record(self, t, d):
        return None

    async def classify_fallback(self, text, ctx, nlu):
        return None


async def load(conv_id: str) -> tuple[Conversation, ShipmentRow]:
    async with sessionmaker()() as s:
        conv = await s.get(Conversation, conv_id)
        if conv is None:
            raise NotFound(conv_id)
        ship = await s.get(ShipmentRow, conv.shipment_id)
        return conv, ship


async def handle_customer_message(conv_id: str, text: str, *, meta: dict | None = None) -> list[str]:
    async with _lock(conv_id):
        conv, ship_row = await load(conv_id)
        ctx = Ctx.from_dict(conv.ctx)
        now = utcnow()
        await _persist_messages(conv_id, "customer", "in", [text], None, meta)
        await record_event(conv.tenant, conv.awb, conv_id, "msg_in", {"chars": len(text)})
        tools = ConvTools(conv, ship_row)
        tools.last_text = text
        agent = Agent(tools, brand_store.get(conv.brand))
        prev_state = ctx.state
        try:
            replies = await agent.handle(ship_from_row(ship_row), ctx, text)
        except Exception:  # noqa: BLE001 - never 500 on a customer; degrade to a human handoff
            log.exception("agent crashed")
            ctx.state, ctx.needs_human, ctx.handoff_reason = "handoff", True, "agent_error"
            replies = [agent._r(ctx, "handoff", ship_from_row(ship_row))]
        if prev_state == "opted_out":
            replies = []
        async with sessionmaker()() as s:
            c = await s.get(Conversation, conv_id)
            assert c is not None
            c.first_customer_at = c.first_customer_at or now
            c.last_customer_at = now
            if replies:
                c.last_outbound_at = utcnow()
            _sync_conv(c, ctx)
            await s.commit()
        await _persist_messages(conv_id, "bot", "out", replies, ctx.lang)
        if ctx.needs_human:
            await record_event(conv.tenant, conv.awb, conv_id, "handoff", {"reason": ctx.handoff_reason})
        bus.publish("ops", {"kind": "conversation", "conversation_id": conv_id})
        return replies


# ---------------------------------------------------------------- ops actions
async def takeover(conv_id: str, agent_name: str, force: bool = False) -> None:
    """Pause the bot and hand the chat to one desk agent. Two agents replying to the same customer
    at once is confusing and can double-book, so a second agent must take over explicitly."""
    async with _lock(conv_id):
        async with sessionmaker()() as s:
            c = await s.get(Conversation, conv_id)
            if c is None:
                raise NotFound(conv_id)
            ctx = Ctx.from_dict(c.ctx)
            prev = c.taken_over_by if ctx.mode == "human" else None
            if prev and prev != agent_name and not force:
                raise TakenOver(prev)
            ctx.mode = "human"
            c.taken_over_by = agent_name
            _sync_conv(c, ctx)
            await s.commit()
            tenant, awb = c.tenant, c.awb
    await record_event(tenant, awb, conv_id, "human_takeover", {"agent": agent_name, **({"from": prev} if prev and prev != agent_name else {})})
    bus.publish("ops", {"kind": "conversation", "conversation_id": conv_id})


async def handback(conv_id: str, agent_name: str) -> None:
    async with _lock(conv_id):
        async with sessionmaker()() as s:
            c = await s.get(Conversation, conv_id)
            if c is None:
                raise NotFound(conv_id)
            ctx = Ctx.from_dict(c.ctx)
            ctx.mode = "bot"
            if ctx.state == "handoff":
                ctx.state, ctx.needs_human = "collecting", False
            _sync_conv(c, ctx)
            await s.commit()
            tenant, awb = c.tenant, c.awb
    await record_event(tenant, awb, conv_id, "handback_to_bot", {"agent": agent_name})
    bus.publish("ops", {"kind": "conversation", "conversation_id": conv_id})


async def agent_send(conv_id: str, agent_name: str, text: str, force: bool = False) -> dict:
    conv, _ = await load(conv_id)
    ctx = Ctx.from_dict(conv.ctx)
    if ctx.state == "opted_out":
        return {"sent": False, "error": "customer_opted_out"}
    if ctx.mode == "human" and conv.taken_over_by and conv.taken_over_by != agent_name:
        return {"sent": False, "error": f"{conv.taken_over_by} is handling this chat. Take over before replying."}
    v = promise_violation(text)
    if v and not force:
        return {"sent": False, "warning": f"Message mentions '{v}'. Brands forbid promising refunds/discounts/free delivery."}
    await _persist_messages(conv_id, "agent", "out", [text], ctx.lang, {"agent": agent_name, "promise_flag": v})
    async with sessionmaker()() as s:
        c = await s.get(Conversation, conv_id)
        c.last_outbound_at = utcnow()
        await s.commit()
    await record_event(conv.tenant, conv.awb, conv_id, "agent_msg", {"agent": agent_name, "promise_flag": v})
    return {"sent": True}


async def ops_action(conv_id: str, agent_name: str, action: str, payload: dict, note: str | None = None, override: bool = False) -> dict:
    """Human resolves a conversation; goes through the same idempotent outbox."""
    async with _lock(conv_id):
        conv, ship = await load(conv_id)
        res = await execute_write(conv.tenant, conv.tms_key, conv.awb, ship.ndr_id, action, payload, conv_id, source=f"agent:{agent_name}",
                                  override=override)
        async with sessionmaker()() as s:
            c = await s.get(Conversation, conv_id)
            ctx = Ctx.from_dict(c.ctx)
            ctx.writes.append({"action": action, "payload": payload, "status": res.status, "by": agent_name})
            if res.error_code == "SECOND_RESCHEDULE_BLOCKED":
                pass
            elif res.ok or res.status == "unknown":
                label = {"reattempt": "reattempt_scheduled", "address": "address_updated", "payment-mode": "prepaid", "rto": "rto_confirmed",
                         "opt-out": "opted_out"}[action]
                ctx.outcome = label if not ctx.outcome or ctx.outcome in ("handoff", "closed_abuse", "handoff_no_reply") else ctx.outcome + "+" + label
                ctx.state = "opted_out" if action == "opt-out" else "resolved"
                ctx.needs_human = False
                ctx.outcome_detail.update({"resolved_by": agent_name, **({"note": note} if note else {})})
            _sync_conv(c, ctx)
            await s.commit()
        await record_event(conv.tenant, conv.awb, conv_id, "ops_resolution", {"agent": agent_name, "action": action, "status": res.status, "note": note})
        bus.publish("ops", {"kind": "conversation", "conversation_id": conv_id})
        return {"status": res.status, "error": res.error_code, "body": res.body}


async def add_note(conv_id: str, agent_name: str, text: str) -> None:
    """Internal desk note on the shipment timeline. Never sent to the customer."""
    conv, _ = await load(conv_id)
    await record_event(conv.tenant, conv.awb, conv_id, "agent_note", {"agent": agent_name, "text": text[:1000]})
    bus.publish("ops", {"kind": "conversation", "conversation_id": conv_id})


async def acknowledge(conv_id: str, agent_name: str, note: str | None = None) -> None:
    """Desk has looked at a flagged chat (TMS drift, handoff) and nothing more is needed: clear the flag."""
    async with _lock(conv_id):
        async with sessionmaker()() as s:
            c = await s.get(Conversation, conv_id)
            if c is None:
                raise NotFound(conv_id)
            ctx = dict(c.ctx or {})
            cleared = ctx.pop("drift", None)
            if ctx.get("handoff_reason") == "tms_drift":
                ctx.pop("handoff_reason")
            ctx["needs_human"] = False
            c.ctx = ctx
            c.needs_human = False
            await s.commit()
            tenant, awb = c.tenant, c.awb
    await record_event(tenant, awb, conv_id, "desk_ack", {"agent": agent_name, "cleared": cleared, **({"note": note} if note else {})})
    bus.publish("ops", {"kind": "conversation", "conversation_id": conv_id})


async def ops_correction(conv_id: str, agent_name: str, correct_outcome: str, note: str | None) -> None:
    """Labelled correction for the learning loop (becomes a DPO pair / Laya sample)."""
    conv, _ = await load(conv_id)
    await record_event(conv.tenant, conv.awb, conv_id, "ops_correction",
                       {"agent": agent_name, "bot_outcome": conv.outcome, "correct_outcome": correct_outcome, "note": note})


# ---------------------------------------------------------------- reminders
async def send_reminder(conv_id: str) -> bool:
    async with _lock(conv_id):
        conv, ship_row = await load(conv_id)
        ctx = Ctx.from_dict(conv.ctx)
        if ctx.reminder_sent or ctx.state in ("opted_out", "resolved", "closed_abuse", "handoff") or ctx.mode == "human" or conv.last_customer_at:
            return False
        if await is_opted_out(conv.tenant, conv.awb):
            return False
        agent = Agent(_NullTools(), brand_store.get(conv.brand))
        text = agent.reminder(ship_from_row(ship_row), ctx)
        ctx.reminder_sent = True
        async with sessionmaker()() as s:
            c = await s.get(Conversation, conv_id)
            c.reminder_at = utcnow()
            c.last_outbound_at = utcnow()
            _sync_conv(c, ctx)
            await s.commit()
        await _persist_messages(conv_id, "bot", "out", [text], ctx.lang, {"template": "reminder"})
        await record_event(conv.tenant, conv.awb, conv_id, "reminder_sent", {})
        return True


async def handoff_no_reply(conv_id: str, place_call: bool = True) -> bool:
    async with _lock(conv_id):
        conv, _ = await load(conv_id)
        ctx = Ctx.from_dict(conv.ctx)
        if not ctx.reminder_sent or conv.last_customer_at or ctx.state in ("opted_out", "resolved", "closed_abuse", "handoff"):
            return False
        ctx.state, ctx.needs_human, ctx.handoff_reason, ctx.outcome = "handoff", True, "no_reply", "handoff_no_reply"
        voice = {}
        if get_settings().voice_enabled and not await is_opted_out(conv.tenant, conv.awb):
            if place_call:
                voice = {"status": "ringing", "requested_at": utcnow().isoformat(), "lang": ctx.lang}
            else:  # quiet hours: the call waits for the morning window
                voice = {"status": "scheduled", "reason": "quiet_hours", "lang": ctx.lang}
        async with sessionmaker()() as s:
            c = await s.get(Conversation, conv_id)
            _sync_conv(c, ctx)
            if voice:
                c.voice_call = voice
            await s.commit()
        await record_event(conv.tenant, conv.awb, conv_id, "handoff", {"reason": "no_reply"})
        if voice.get("status") == "ringing":
            await record_event(conv.tenant, conv.awb, conv_id, "voice_call_placed", {"lang": ctx.lang})
            bus.publish(f"conv:{conv_id}", {"kind": "voice_call", "status": "ringing"})
        elif voice:
            await record_event(conv.tenant, conv.awb, conv_id, "voice_call_deferred", {"reason": "quiet_hours"})
        bus.publish("ops", {"kind": "conversation", "conversation_id": conv_id})
        return True


async def place_scheduled_call(conv_id: str) -> bool:
    """Ring a voice call that was held back by quiet hours."""
    async with _lock(conv_id):
        async with sessionmaker()() as s:
            c = await s.get(Conversation, conv_id)
            if c is None or (c.voice_call or {}).get("status") != "scheduled" or c.status in ("resolved", "opted_out", "closed_abuse"):
                return False
            if c.mode == "human" or await is_opted_out(c.tenant, c.awb):
                c.voice_call = {**(c.voice_call or {}), "status": "cancelled"}
                await s.commit()
                return False
            c.voice_call = {"status": "ringing", "requested_at": utcnow().isoformat(), "lang": c.lang}
            await s.commit()
            tenant, awb, lang = c.tenant, c.awb, c.lang
    await record_event(tenant, awb, conv_id, "voice_call_placed", {"lang": lang, "after": "quiet_hours"})
    bus.publish(f"conv:{conv_id}", {"kind": "voice_call", "status": "ringing"})
    bus.publish("ops", {"kind": "conversation", "conversation_id": conv_id})
    return True


# ---------------------------------------------------------------- TMS status sync
RESCUE_ACTIONS = ("reattempt_scheduled", "address_updated", "prepaid")
TERMINAL = ("DELIVERED", "RTO_DELIVERED", "CANCELLED", "LOST")


def drift(outcome: str | None, tms_status: str) -> str | None:
    """Our recorded outcome vs. what the TMS now says. A mismatch means someone (courier, another
    tool, a desk agent outside the console) changed the shipment, or a write never really landed."""
    st = (tms_status or "").upper()
    o = outcome or ""
    rescued = any(r in o for r in RESCUE_ACTIONS)
    if rescued and st.startswith("RTO"):
        return "rescued_but_tms_rto"
    if "reattempt_scheduled" in o and st == "NDR":
        return "reattempt_missing_in_tms"
    if "rto_confirmed" in o and st in ("REATTEMPT_SCHEDULED", "OUT_FOR_DELIVERY"):
        return "rto_but_tms_reattempt"
    return None


async def sync_status(conv_id: str) -> dict:
    """Re-read one resolved shipment from the TMS. Records status changes; flags drift to the desk."""
    conv, ship = await load(conv_id)
    tms = get_tms(conv.tms_key or None)
    sh = await tms.get_shipment(conv.awb, priority=2, budget_s=15)
    new = str(sh.get("status") or "").upper()
    old = (ship.tms_status or "").upper()
    d = drift(conv.outcome, new)
    async with sessionmaker()() as s:
        row = await s.get(ShipmentRow, ship.id)
        c = await s.get(Conversation, conv_id)
        if new:
            row.tms_status = new
        ctx = dict(c.ctx or {})
        ctx["tms_synced_at"] = utcnow().isoformat()
        flag = d and ctx.get("drift") != d
        if flag:
            ctx["drift"] = d
            ctx["handoff_reason"] = "tms_drift"
            ctx["needs_human"] = True
            c.needs_human = True
        c.ctx = ctx
        await s.commit()
    if new and new != old:
        await record_event(conv.tenant, conv.awb, conv_id, "tms_status_changed", {"from": old, "to": new})
        if new == "DELIVERED" and any(r in (conv.outcome or "") for r in RESCUE_ACTIONS):
            await record_event(conv.tenant, conv.awb, conv_id, "delivered_after_rescue", {})
    if flag:
        await record_event(conv.tenant, conv.awb, conv_id, "tms_drift", {"kind": d, "tms_status": new, "outcome": conv.outcome})
        bus.publish("ops", {"kind": "conversation", "conversation_id": conv_id})
    return {"status": new, "changed": bool(new and new != old), "drift": d}


async def advance_timers(conv_id: str) -> dict:
    """Eval/demo helper: pretend the reminder (then handoff) timeout has elapsed."""
    async with sessionmaker()() as s:
        c = await s.get(Conversation, conv_id)
        if c is None:
            raise NotFound(conv_id)
        st = get_settings()
        back = timedelta(seconds=max(st.reminder_after_s, st.handoff_after_s) + 1)
        c.last_outbound_at = (c.last_outbound_at or utcnow()) - back
        if c.reminder_at:
            c.reminder_at = c.reminder_at - back
        await s.commit()
    sent = await send_reminder(conv_id)
    handed = False if sent else await handoff_no_reply(conv_id)
    conv, _ = await load(conv_id)
    async with sessionmaker()() as s:
        msgs = (await s.execute(select(Message).where(Message.conversation_id == conv_id).order_by(Message.id))).scalars().all()
    return {"reminder_sent": sent, "handed_off": handed, "status": conv.status,
            "messages": [{"text": m.text} for m in msgs if m.direction == "out" and m.meta.get("template") == "reminder"][-1:] if sent else []}


async def log_llm_call(d: dict) -> None:
    async with sessionmaker()() as s:
        s.add(LLMCall(**d))
        if d.get("conversation_id"):
            c = await s.get(Conversation, d["conversation_id"])
            if c:
                c.llm_cost_inr = (c.llm_cost_inr or 0) + float(d.get("cost_inr") or 0)
        await s.commit()
