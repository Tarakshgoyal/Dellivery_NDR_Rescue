"""Automated-test hooks. Contract kept EXACTLY as specified; enabled with EVAL_HOOKS_ENABLED=true.

POST /api/eval/conversations            {"awb","tms_api_key"} -> {"conversation_id","messages":[{"text"}]}
POST /api/eval/conversations/{id}/messages  {"text"}         -> {"messages":[{"text"}]}  (after any TMS write-back)
Extra (not graded): POST /api/eval/conversations/{id}/advance -> fast-forwards the no-reply timer.
"""
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..agent import service
from ..config import get_settings

router = APIRouter(prefix="/api/eval", tags=["eval"])
log = logging.getLogger("app.eval")
TURN_BUDGET_S = 85.0


class StartReq(BaseModel):
    awb: str
    tms_api_key: str


class MsgReq(BaseModel):
    text: str


def _guard() -> None:
    if not get_settings().eval_hooks_enabled:
        raise HTTPException(404, "eval hooks disabled")


@router.post("/conversations")
async def start(req: StartReq):
    _guard()
    try:
        conv, msgs = await asyncio.wait_for(service.start_conversation(req.tms_api_key, req.awb.strip(), source="eval"), TURN_BUDGET_S)
    except service.NotFound as e:
        raise HTTPException(404, str(e)) from e
    return {"conversation_id": conv.id, "messages": [{"text": m} for m in msgs]}


@router.post("/conversations/{conversation_id}/messages")
async def message(conversation_id: str, req: MsgReq):
    _guard()
    try:
        # shield: if we ever hit the budget, the turn (and its write-back) still completes in the background
        task = asyncio.ensure_future(service.handle_customer_message(conversation_id, req.text))
        replies = await asyncio.wait_for(asyncio.shield(task), TURN_BUDGET_S)
    except service.NotFound as e:
        raise HTTPException(404, "unknown conversation") from e
    except TimeoutError:
        log.error("eval turn exceeded budget for %s", conversation_id)
        replies = []
    return {"messages": [{"text": r} for r in replies]}


@router.post("/conversations/{conversation_id}/advance")
async def advance(conversation_id: str):
    _guard()
    try:
        return await service.advance_timers(conversation_id)
    except service.NotFound as e:
        raise HTTPException(404, "unknown conversation") from e
