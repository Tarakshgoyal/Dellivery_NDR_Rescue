"""Background loops running inside the API process (one Render instance is enough)."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import select

from .. import activity
from ..agent import service
from ..clock import utcnow
from ..config import get_settings
from ..db.models import Conversation, OutboxWrite
from ..db.session import sessionmaker
from ..quiet import in_quiet_hours
from ..tms.client import TMSError
from ..tms.idempotency import effect_present
from ..tms.registry import get_tms
from .poller import poll_once

log = logging.getLogger("app.workers")


async def reminder_tick() -> dict:
    """One reminder, then a handoff to the desk. Reminders and voice calls wait out quiet hours;
    the handoff itself (internal) does not."""
    st = get_settings()
    now = utcnow()
    quiet = in_quiet_hours()
    sent = handed = called = 0
    async with sessionmaker()() as s:
        due_rem = (await s.execute(select(Conversation.id).where(
            Conversation.status.in_(("opened",)), Conversation.last_customer_at.is_(None), Conversation.reminder_at.is_(None),
            Conversation.mode == "bot", Conversation.last_outbound_at < now - timedelta(seconds=st.reminder_after_s)).limit(200))).scalars().all()
        due_hand = (await s.execute(select(Conversation.id).where(
            Conversation.status.in_(("opened",)), Conversation.last_customer_at.is_(None), Conversation.reminder_at.is_not(None),
            Conversation.reminder_at < now - timedelta(seconds=st.handoff_after_s)).limit(200))).scalars().all()
        scheduled = [] if quiet else (await s.execute(select(Conversation.id).where(
            Conversation.status == "handoff", Conversation.outcome == "handoff_no_reply").limit(200))).scalars().all()
    if not quiet:
        for cid in due_rem:
            sent += int(await service.send_reminder(cid))
        for cid in scheduled:
            called += int(await service.place_scheduled_call(cid))
    for cid in due_hand:
        handed += int(await service.handoff_no_reply(cid, place_call=not quiet))
    return {"reminders": sent, "handoffs": handed, "calls_placed": called, "quiet_hours": quiet}


async def status_sync_tick(limit: int = 8) -> dict:
    """Close the loop with the TMS: re-read shipments we resolved (oldest sync first) to record what
    happened next (delivered / RTO) and catch drift between our outcome and the TMS. Background
    priority and a small batch so it never competes with live conversations for rate limit."""
    st = get_settings()
    cutoff = utcnow() - timedelta(seconds=st.status_sync_interval_s)
    async with sessionmaker()() as s:
        rows = (await s.execute(select(Conversation).where(
            Conversation.status == "resolved", Conversation.source != "eval").order_by(Conversation.resolved_at.desc()).limit(300))).scalars().unique().all()
    due = []
    for c in rows:
        if c.shipment and (c.shipment.tms_status or "").upper() in service.TERMINAL:
            continue
        synced = (c.ctx or {}).get("tms_synced_at")
        if synced and synced > cutoff.isoformat():
            continue
        due.append((synced or "", c.id))
    due.sort()
    out = {"checked": 0, "changed": 0, "drift": 0}
    for _, cid in due[:limit]:
        try:
            r = await service.sync_status(cid)
        except TMSError as e:
            log.info("status sync paused: %s", e)
            break
        out["checked"] += 1
        out["changed"] += int(r["changed"])
        out["drift"] += int(bool(r["drift"]))
    return out


async def reconcile_tick() -> dict:
    """Finish writes whose outcome was unknown (budget ran out mid-retry): read back, then
    re-send with the SAME idempotency key only if the effect is missing."""
    fixed = 0
    async with sessionmaker()() as s:
        rows = (await s.execute(select(OutboxWrite).where(OutboxWrite.status.in_(("unknown", "pending")),
                                                          OutboxWrite.updated_at < utcnow() - timedelta(seconds=20)).limit(20))).scalars().all()
        for w in rows:
            tms = get_tms(w.tms_key or None)
            try:
                sh = await tms.get_shipment(w.awb, priority=1)
                if effect_present(w.action, w.payload, sh):
                    w.status = "verified_after_loss"
                    w.log = (w.log or []) + ["reconciler: effect found"]
                else:
                    res = await tms.write(w.action, w.awb, w.payload, w.idem_key, budget_s=30)
                    w.status, w.error_code = res.status, res.error_code
                    w.log = (w.log or []) + ["reconciler: re-sent with same key"] + res.log
                    w.attempts = (w.attempts or 0) + res.attempts
                fixed += 1
            except TMSError as e:
                w.log = (w.log or []) + [f"reconciler: {e}"]
            await s.commit()
            await service.record_event(w.tenant, w.awb, w.conversation_id, "tms_write_reconciled", {"action": w.action, "status": w.status})
    return {"reconciled": fixed}


async def _loop(name: str, fn, interval: float) -> None:
    while True:
        try:
            if name == "poller" or activity.loops_awake():
                await fn()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("%s loop failed", name)
        await asyncio.sleep(interval)


def start_background() -> list[asyncio.Task]:
    st = get_settings()
    tasks = []
    if st.workers_enabled:
        tasks.append(asyncio.create_task(_loop("reminders", reminder_tick, 15)))
        tasks.append(asyncio.create_task(_loop("reconcile", reconcile_tick, 30)))
        if st.status_sync_enabled:
            tasks.append(asyncio.create_task(_loop("status_sync", status_sync_tick, 60)))
    if st.poller_enabled and st.tms_api_key:
        tasks.append(asyncio.create_task(_loop("poller", poll_once, st.poll_interval_s)))
    return tasks
