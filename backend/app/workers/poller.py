"""NDR ingestion: poll the paginated feed (the webhook drops events, so polling is the source of
truth). Upserts shipments keyed on (tenant, awb) and opens a chat for NDRs we haven't contacted.
Uses background priority so it never starves live conversations of rate-limit budget."""
from __future__ import annotations

import logging

from sqlalchemy import select

from ..agent import service
from ..config import get_settings
from ..db.models import KV, Conversation
from ..db.session import sessionmaker
from ..quiet import in_quiet_hours, window_opens_at
from ..tms.client import TMSError
from ..tms.idempotency import tenant_of
from ..tms.registry import get_tms

log = logging.getLogger("app.poller")


async def _checkpoint(key: str, value: dict | None = None) -> dict:
    async with sessionmaker()() as s:
        row = await s.get(KV, key)
        if value is not None:
            if row is None:
                s.add(KV(key=key, value=value))
            else:
                row.value = value
            await s.commit()
            return value
        return dict(row.value) if row else {}


async def poll_once(max_new: int | None = None, api_key: str | None = None, respect_quiet: bool = True) -> dict:
    st = get_settings()
    if respect_quiet and in_quiet_hours():
        # opening a chat is proactive outreach; NDRs stay in the TMS feed and are picked up at 09:00
        opens = window_opens_at()
        return {"skipped": "quiet_hours", "resumes_at": opens.isoformat() if opens else None, "new_conversations": 0}
    key = api_key or st.tms_api_key
    if not key:
        return {"error": "no TMS key"}
    tenant = tenant_of(key)
    cp_key = f"poll:{tenant}"
    cp = await _checkpoint(cp_key)
    start = int(cp.get("page", 1))
    limit = st.poll_autostart_max if max_new is None else max_new
    seen = new = pages = 0
    tms = get_tms(key)
    try:
        async for page, items in tms.iter_ndrs("open", 50, start_page=start):
            pages += 1
            for ndr in items:
                seen += 1
                async with sessionmaker()() as s:
                    exists = (await s.execute(select(Conversation.id).where(Conversation.tenant == tenant, Conversation.awb == ndr["awb"]))).first()
                if exists:
                    continue
                if new >= limit:
                    await service.upsert_shipment(tenant, ndr)
                    continue
                await service.start_conversation(key, ndr["awb"], source="poller", ndr=ndr)
                new += 1
            await _checkpoint(cp_key, {"page": page + 1})
            if new >= limit and pages >= 1:
                break
        else:
            await _checkpoint(cp_key, {"page": 1})  # full scan done, start over next time
    except TMSError as e:
        log.warning("poll interrupted: %s (resumes from checkpoint)", e)
        return {"pages": pages, "seen": seen, "new_conversations": new, "interrupted": True}
    return {"pages": pages, "seen": seen, "new_conversations": new}
