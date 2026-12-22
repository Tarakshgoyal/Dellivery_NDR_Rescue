"""ndr.created webhook: a fast path only. Karan says it drops events, so the poller remains the
source of truth; both paths dedupe on (tenant, awb)."""
from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import select

from ..agent import service
from ..config import get_settings
from ..db.models import Conversation
from ..db.session import sessionmaker
from ..tms.idempotency import tenant_of

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.post("/tms")
async def tms_webhook(req: Request):
    body = await req.json()
    ndr = body.get("data") or body.get("ndr") or body
    if not isinstance(ndr, dict) or "awb" not in ndr:
        return {"ok": False, "ignored": True}
    key = get_settings().tms_api_key
    tenant = tenant_of(key)
    async with sessionmaker()() as s:
        if (await s.execute(select(Conversation.id).where(Conversation.tenant == tenant, Conversation.awb == ndr["awb"]))).first():
            return {"ok": True, "duplicate": True}
    conv, _ = await service.start_conversation(key, ndr["awb"], source="webhook", ndr=ndr if "reason_code" in ndr else None)
    return {"ok": True, "conversation_id": conv.id}
