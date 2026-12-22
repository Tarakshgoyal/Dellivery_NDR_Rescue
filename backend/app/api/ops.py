"""Ops console API: live list, conversation view, takeover, resolution, config, health."""
from __future__ import annotations

import asyncio
import csv
import io
import json
from datetime import UTC
from pathlib import Path

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sse_starlette.sse import EventSourceResponse

from ..agent import service
from ..brands import store as brand_store
from ..channels import telegram
from ..clock import utcnow
from ..config import get_settings
from ..db.models import Conversation, Event, Message, OutboxWrite, Shipment
from ..db.session import sessionmaker
from ..llm.router import get_router
from ..nlu.laya import model as laya_model
from ..privacy.vault import mask_phone_display
from ..pubsub import bus
from ..quiet import status as quiet_status
from ..tms.client import TMSError
from ..tms.registry import all_clients, get_tms
from .auth import auth_required, require_ops

router = APIRouter(prefix="/api/ops", tags=["ops"], dependencies=[Depends(require_ops)])
EVAL_REPORT = Path(__file__).resolve().parents[2] / "eval" / "reports" / "latest.json"
MACROS = Path(__file__).resolve().parents[1] / "replies" / "macros.yaml"


def _iso(d):
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return d.isoformat()


def _age_min(d) -> float | None:
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return round((utcnow() - d).total_seconds() / 60, 1)


def conv_summary(c: Conversation, last: Message | None = None) -> dict:
    sh = c.shipment
    return {
        "id": c.id, "awb": c.awb, "brand": c.brand, "reason_code": c.reason_code, "status": c.status, "mode": c.mode, "lang": c.lang,
        "outcome": c.outcome, "needs_human": c.needs_human, "source": c.source, "channel": c.channel,
        "customer": (sh.customer_name.split()[0] if sh and sh.customer_name else ""), "phone": mask_phone_display(sh.phone if sh else ""),
        "city": (sh.address or {}).get("city") if sh else None, "cod_amount": sh.cod_amount if sh else None,
        "created_at": _iso(c.created_at), "updated_at": _iso(c.updated_at), "age_min": _age_min(c.created_at),
        "last_customer_at": _iso(c.last_customer_at), "resolved_at": _iso(c.resolved_at), "taken_over_by": c.taken_over_by,
        "reminder_sent": c.reminder_at is not None, "voice_call": c.voice_call or {}, "chat_token": c.chat_token,
        "last_message": ({"sender": last.sender, "text": last.text[:140], "at": _iso(last.created_at)} if last else None),
        "handoff_reason": (c.ctx or {}).get("handoff_reason"), "drift": (c.ctx or {}).get("drift"),
        "tms_status": sh.tms_status if sh else None,
    }


def _filtered(status=None, reason=None, brand=None, lang=None, outcome=None, needs_human=None, source=None, q=None):
    stmt = select(Conversation)
    if status:
        stmt = stmt.where(Conversation.status.in_(status.split(",")))
    if reason:
        stmt = stmt.where(Conversation.reason_code == reason)
    if brand:
        stmt = stmt.where(Conversation.brand == brand)
    if lang:
        stmt = stmt.where(Conversation.lang == lang)
    if outcome:
        stmt = stmt.where(Conversation.outcome.like(f"%{outcome}%"))
    if needs_human is not None:
        stmt = stmt.where(Conversation.needs_human == needs_human)
    if source:
        stmt = stmt.where(Conversation.source == source)
    if q:
        stmt = stmt.where(or_(Conversation.awb.ilike(f"%{q}%"), Conversation.id == q))
    return stmt


@router.get("/session")
async def session_info():
    """Console bootstrap: token accepted (or not required), plus switches the UI shows."""
    return {"ok": True, "auth_required": auth_required(), "quiet_hours": quiet_status(),
            "eval_hooks": get_settings().eval_hooks_enabled, "telegram": await _telegram_status()}


async def _telegram_status() -> dict:
    bot = telegram.get_bot()
    return {"enabled": bot is not None, "username": (await bot.me()) if bot else None}


@router.get("/conversations")
async def list_conversations(status: str | None = None, reason: str | None = None, brand: str | None = None, lang: str | None = None,
                             outcome: str | None = None, needs_human: bool | None = None, source: str | None = None, q: str | None = None,
                             limit: int = Query(100, le=500), offset: int = 0):
    async with sessionmaker()() as s:
        stmt = _filtered(status, reason, brand, lang, outcome, needs_human, source, q)
        total = (await s.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        rows = (await s.execute(stmt.order_by(Conversation.needs_human.desc(), Conversation.updated_at.desc()).limit(limit).offset(offset))).scalars().unique().all()
        ids = [r.id for r in rows]
        last: dict[str, Message] = {}
        if ids:
            sub = select(Message.conversation_id, func.max(Message.id).label("mid")).where(Message.conversation_id.in_(ids)).group_by(Message.conversation_id).subquery()
            for m in (await s.execute(select(Message).join(sub, Message.id == sub.c.mid))).scalars():
                last[m.conversation_id] = m
        facets = {}
        for col in ("status", "reason_code", "brand", "lang"):
            c = getattr(Conversation, col)
            facets[col] = {k or "": v for k, v in (await s.execute(select(c, func.count()).group_by(c))).all()}
        facets["needs_human"] = {"true": (await s.execute(select(func.count()).where(Conversation.needs_human.is_(True)))).scalar_one()}
    return {"total": total, "items": [conv_summary(r, last.get(r.id)) for r in rows], "facets": facets}


async def _telegram_info(c: Conversation) -> dict:
    bot = telegram.get_bot()
    if bot is None:
        return {"enabled": False}
    await bot.me()
    link = await telegram.link_for(c.id)
    return {"enabled": True, "linked": link is not None, "url": bot.deep_link(c.chat_token),
            "linked_at": _iso(link.linked_at) if link else None}


@router.get("/conversations/{cid}")
async def get_conversation(cid: str):
    async with sessionmaker()() as s:
        c = await s.get(Conversation, cid)
        if c is None:
            raise HTTPException(404)
        sh = await s.get(Shipment, c.shipment_id)
        msgs = (await s.execute(select(Message).where(Message.conversation_id == cid).order_by(Message.id))).scalars().all()
        evs = (await s.execute(select(Event).where(Event.tenant == c.tenant, Event.awb == c.awb).order_by(Event.id))).scalars().all()
        outbox = (await s.execute(select(OutboxWrite).where(OutboxWrite.tenant == c.tenant, OutboxWrite.awb == c.awb).order_by(OutboxWrite.id))).scalars().all()
    ctx = c.ctx or {}
    return {
        "conversation": conv_summary(c),
        "telegram": await _telegram_info(c),
        "ctx": {k: ctx.get(k) for k in ("state", "slots", "pending", "pending_kind", "asked", "strikes", "outcome", "outcome_detail", "writes", "handoff_reason", "drift", "tms_synced_at")},
        "shipment": {"awb": sh.awb, "ndr_id": sh.ndr_id, "brand": sh.brand, "reason_code": sh.reason_code, "courier_remark": sh.courier_remark,
                     "attempt_no": sh.attempt_no, "attempted_at": sh.attempted_at, "cod_amount": sh.cod_amount, "customer_name": sh.customer_name,
                     "phone": mask_phone_display(sh.phone), "preferred_language": sh.preferred_language, "address": sh.address, "items": sh.items,
                     "tms_status": sh.tms_status, "opted_out": sh.opted_out},
        "messages": [{"id": m.id, "direction": m.direction, "sender": m.sender, "text": m.text, "lang": m.lang, "meta": m.meta, "at": _iso(m.created_at)} for m in msgs],
        "timeline": [{"id": e.id, "type": e.type, "data": e.data, "at": _iso(e.at), "conversation_id": e.conversation_id} for e in evs],
        "writes": [{"id": w.id, "action": w.action, "payload": w.payload, "status": w.status, "attempts": w.attempts, "error_code": w.error_code,
                    "idem_key": w.idem_key, "log": w.log, "at": _iso(w.created_at)} for w in outbox],
    }


@router.get("/conversations/{cid}/tms")
async def tms_view(cid: str):
    conv, _ = await service.load(cid)
    try:
        return await get_tms(conv.tms_key or None).get_shipment(conv.awb, priority=1)
    except TMSError as e:
        raise HTTPException(502, f"TMS unavailable: {e}") from e


class AgentReq(BaseModel):
    agent: str = Field("ops", max_length=80)
    text: str | None = Field(None, max_length=2000)
    force: bool = False


class ActionReq(BaseModel):
    agent: str = "ops"
    action: str
    payload: dict = {}
    note: str | None = None
    override: bool = False  # desk explicitly replaces an existing re-attempt booking


class CorrectionReq(BaseModel):
    agent: str = "ops"
    correct_outcome: str
    note: str | None = None


@router.post("/conversations/{cid}/takeover")
async def takeover(cid: str, req: AgentReq):
    try:
        await service.takeover(cid, req.agent, req.force)
    except service.TakenOver as e:
        raise HTTPException(409, {"error": "taken_over", "taken_over_by": e.owner,
                                  "message": f"{e.owner} is already handling this chat."}) from e
    return {"ok": True}


class NoteReq(BaseModel):
    agent: str = Field("ops", max_length=80)
    text: str = Field(..., min_length=1, max_length=1000)


@router.post("/conversations/{cid}/note")
async def note(cid: str, req: NoteReq):
    await service.add_note(cid, req.agent, req.text.strip())
    return {"ok": True}


@router.post("/conversations/{cid}/ack")
async def acknowledge(cid: str, req: AgentReq):
    await service.acknowledge(cid, req.agent, req.text)
    return {"ok": True}


def _load_macros() -> dict:
    return yaml.safe_load(MACROS.read_text(encoding="utf-8")) or {}


@router.get("/conversations/{cid}/macros")
async def macros(cid: str, agent: str = "ops", lang: str | None = None):
    """Canned replies in the chat's language, placeholders filled. All pass the promise filter."""
    conv, ship = await service.load(cid)
    lg = lang or conv.lang or "en"
    first = (ship.customer_name or "").split()[0] if ship.customer_name else ""
    item = ship.items[0]["name"] if ship.items else "order"
    vals = {"name": first, "brand": conv.brand or "Dellivery", "item": item, "agent": agent,
            "contact": brand_store.get(conv.brand).ops_contact}
    out = []
    for mid, m in _load_macros().items():
        text = (m.get(lg) or m.get("en") or "").format(**vals).replace(" ,", ",").replace("  ", " ")
        out.append({"id": mid, "title": m.get("title", mid), "text": text, "lang": lg if m.get(lg) else "en"})
    return {"lang": lg, "macros": out}


@router.post("/conversations/{cid}/handback")
async def handback(cid: str, req: AgentReq):
    await service.handback(cid, req.agent)
    return {"ok": True}


@router.post("/conversations/{cid}/send")
async def send(cid: str, req: AgentReq):
    if not req.text:
        raise HTTPException(400, "text required")
    return await service.agent_send(cid, req.agent, req.text, req.force)


@router.post("/conversations/{cid}/action")
async def action(cid: str, req: ActionReq):
    if req.action not in ("reattempt", "address", "payment-mode", "rto", "opt-out"):
        raise HTTPException(400, "bad action")
    return await service.ops_action(cid, req.agent, req.action, req.payload, req.note, req.override)


@router.post("/conversations/{cid}/correction")
async def correction(cid: str, req: CorrectionReq):
    await service.ops_correction(cid, req.agent, req.correct_outcome, req.note)
    return {"ok": True}


@router.get("/stream")
async def stream(request: Request):
    q = bus.subscribe("ops")

    async def gen():
        try:
            yield {"event": "hello", "data": "{}"}
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15)
                    yield {"event": "update", "data": json.dumps(item)}
                except TimeoutError:
                    yield {"event": "ping", "data": "{}"}
        finally:
            bus.unsubscribe("ops", q)

    return EventSourceResponse(gen())


class SimReq(BaseModel):
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    language: str = "en"
    customer_name: str = "Demo Customer"


@router.post("/simulate")
async def simulate(req: SimReq):
    """Create a fresh NDR in the TMS sandbox and open a chat for it (live demo)."""
    try:
        ndr = await get_tms().create_sandbox_ndr(req.reason_code, req.language, req.customer_name)
    except TMSError as e:
        raise HTTPException(502, f"TMS unavailable: {e}") from e
    conv, msgs = await service.start_conversation(None, ndr["awb"], source="demo", ndr=ndr)
    bot = telegram.get_bot()
    tg = bot.deep_link(conv.chat_token) if bot and await bot.me() else None
    return {"conversation_id": conv.id, "chat_token": conv.chat_token, "awb": ndr["awb"], "messages": msgs, "telegram_url": tg}


@router.post("/ingest/run")
async def ingest_now(max_new: int = 25, ignore_quiet: bool = False):
    from ..workers.poller import poll_once

    return await poll_once(max_new=max_new, respect_quiet=not ignore_quiet)


@router.post("/sync/run")
async def sync_now(limit: int = Query(8, le=25)):
    """Re-read resolved shipments from the TMS now (normally every few minutes in the background)."""
    from ..workers.loops import status_sync_tick

    return await status_sync_tick(limit)


@router.post("/conversations/{cid}/sync")
async def sync_one(cid: str):
    try:
        return await service.sync_status(cid)
    except TMSError as e:
        raise HTTPException(502, f"TMS unavailable: {e}") from e


EXPORT_COLS = ["conversation_id", "awb", "brand", "reason_code", "source", "lang", "status", "outcome", "needs_human", "handoff_reason",
               "taken_over_by", "reminder_sent", "created_at", "first_reply_at", "resolved_at", "minutes_to_resolve", "reattempt_date",
               "reattempt_slot", "tms_status", "drift", "phone_masked", "city"]


@router.get("/export.csv")
async def export_csv(status: str | None = None, reason: str | None = None, brand: str | None = None, lang: str | None = None,
                     outcome: str | None = None, needs_human: bool | None = None, source: str | None = None, q: str | None = None):
    """Outcomes for finance / brand reports. Minimised: masked phone and city only, no names or addresses."""
    async with sessionmaker()() as s:
        rows = (await s.execute(_filtered(status, reason, brand, lang, outcome, needs_human, source, q)
                                .order_by(Conversation.created_at.desc()).limit(20000))).scalars().unique().all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(EXPORT_COLS)
    for c in rows:
        ctx, sh = c.ctx or {}, c.shipment
        slots = ctx.get("slots") or {}
        ttr = None
        if c.resolved_at and c.created_at:
            a, b = c.created_at, c.resolved_at
            a = a.replace(tzinfo=UTC) if a.tzinfo is None else a
            b = b.replace(tzinfo=UTC) if b.tzinfo is None else b
            ttr = round((b - a).total_seconds() / 60, 1)
        w.writerow([c.id, c.awb, c.brand, c.reason_code, c.source, c.lang, c.status, c.outcome or "", int(c.needs_human),
                    ctx.get("handoff_reason") or "", c.taken_over_by or "", int(c.reminder_at is not None), _iso(c.created_at),
                    _iso(c.first_customer_at) or "", _iso(c.resolved_at) or "", "" if ttr is None else ttr, slots.get("date") or "",
                    slots.get("slot") or "", sh.tms_status if sh else "", ctx.get("drift") or "",
                    mask_phone_display(sh.phone if sh else ""), ((sh.address or {}).get("city") if sh else "") or ""])
    data = "\ufeff" + buf.getvalue()  # BOM so Excel opens Hindi/Tamil brand names correctly
    return StreamingResponse(iter([data]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="ndr-outcomes.csv"'})


@router.get("/pincode/{pin}")
async def pincode(pin: str):
    try:
        return await get_tms().pincode(pin)
    except TMSError as e:
        raise HTTPException(502, str(e)) from e


@router.get("/brands")
async def brands():
    return {"brands": await brand_store.load_all(), "default": brand_store.default_cfg()}


@router.put("/brands/{brand}")
async def save_brand(brand: str, cfg: dict):
    allowed = {"tone", "allowed_actions", "languages", "ops_contact", "reminder_after_min"}
    return await brand_store.save(brand, {k: v for k, v in cfg.items() if k in allowed})


@router.get("/router")
async def router_health():
    h = get_router().health()
    cand = laya_model.CANDIDATE
    h["laya_candidate"] = {"exists": cand.exists()}
    gate = cand.with_suffix(".gate.json")
    if gate.exists():
        h["laya_candidate"]["gate"] = json.loads(gate.read_text(encoding="utf-8"))
    return h


class ModeReq(BaseModel):
    mode: str


@router.put("/router")
async def set_mode(req: ModeReq):
    try:
        get_router().set_mode(req.mode)
    except ValueError as e:
        raise HTTPException(400, "bad mode") from e
    return {"mode": req.mode}


@router.get("/eval/latest")
async def eval_latest():
    if not EVAL_REPORT.exists():
        return {"available": False}
    return {"available": True, **json.loads(EVAL_REPORT.read_text(encoding="utf-8"))}


@router.get("/tms/health")
async def tms_health():
    async with sessionmaker()() as s:
        counts = dict((await s.execute(select(OutboxWrite.status, func.count()).group_by(OutboxWrite.status))).all())
    clients = {}
    for k, c in all_clients().items():
        clients[k[:8] + "..."] = {"limiter": c.limiter.snapshot(), "stats": c.stats.__dict__}
    return {"outbox": counts, "clients": clients, "base_url": get_settings().tms_base_url}


@router.get("/outbox")
async def outbox(status: str | None = None, limit: int = 100):
    async with sessionmaker()() as s:
        stmt = select(OutboxWrite).order_by(OutboxWrite.id.desc()).limit(limit)
        if status:
            stmt = stmt.where(OutboxWrite.status == status)
        rows = (await s.execute(stmt)).scalars().all()
    return [{"id": w.id, "awb": w.awb, "action": w.action, "payload": w.payload, "status": w.status, "attempts": w.attempts,
             "error_code": w.error_code, "log": w.log, "at": _iso(w.created_at)} for w in rows]

