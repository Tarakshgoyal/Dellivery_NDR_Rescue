"""Customer-facing WhatsApp-style web chat (+ the browser voice-call bonus)."""
from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sse_starlette.sse import EventSourceResponse

from ..agent import service
from ..agent.orchestrator import Ctx
from ..channels import telegram
from ..db.models import Conversation, Message
from ..db.session import sessionmaker
from ..pubsub import bus
from .ops import _iso

router = APIRouter(prefix="/api/chat", tags=["chat"])

VOICE_PROMPTS = {
    "en": "Hello, this is {brand} delivery. We couldn't deliver your {item}. Please say when we should come again, for example 'tomorrow evening', or choose an option on screen.",
    "hinglish": "Namaste, {brand} delivery se bol rahe hain. Aapka {item} deliver nahi ho paya. Bataiye hum kab aayein, jaise 'kal shaam', ya screen par option chuniye.",
    "hi": "नमस्ते, {brand} डिलीवरी से बोल रहे हैं। आपका {item} डिलीवर नहीं हो पाया। बताइए हम कब आएँ, जैसे 'कल शाम', या स्क्रीन पर विकल्प चुनिए।",
    "ta": "வணக்கம், {brand} டெலிவரியிலிருந்து பேசுகிறோம். உங்கள் {item} டெலிவரி செய்ய முடியவில்லை. எப்போது வரலாம் என்று சொல்லுங்கள், உதாரணமாக 'நாளை மாலை', அல்லது திரையில் தேர்வு செய்யுங்கள்.",
}
VOICE_OPTIONS = {
    "en": ["Tomorrow morning", "Tomorrow evening", "Day after tomorrow afternoon", "I want to pay online", "I don't want this order"],
    "hinglish": ["Kal subah", "Kal shaam", "Parso dopahar", "Online pay karna hai", "Mujhe nahi chahiye"],
    "hi": ["कल सुबह", "कल शाम", "परसों दोपहर", "ऑनलाइन भुगतान करना है", "मुझे नहीं चाहिए"],
    "ta": ["நாளை காலை", "நாளை மாலை", "நாளை மறுநாள் மதியம்", "ஆன்லைனில் செலுத்த வேண்டும்", "எனக்கு வேண்டாம்"],
}

VOICE_CONFIRM = {
    "en": ["Yes, correct", "No, change it"],
    "hinglish": ["Haan, sahi hai", "Nahi, badalna hai"],
    "hi": ["हाँ, सही है", "नहीं, बदलना है"],
    "ta": ["ஆம், சரி", "இல்லை, மாற்ற வேண்டும்"],
}


# The chat page is public (keyed only by its unguessable token), so cap how fast one chat can post:
# a stuck client or a script can't run up LLM calls or flood the desk queue.
CHAT_MAX_PER_MIN = 20
_recent: dict[str, deque] = defaultdict(deque)


def _rate_ok(token: str, now: float | None = None) -> bool:
    now = time.monotonic() if now is None else now
    q = _recent[token]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= CHAT_MAX_PER_MIN:
        return False
    q.append(now)
    return True


async def _by_token(token: str) -> Conversation:
    async with sessionmaker()() as s:
        c = (await s.execute(select(Conversation).where(Conversation.chat_token == token))).scalars().first()
        if c is None:
            raise HTTPException(404, "chat not found")
        return c


async def _telegram_url(c: Conversation) -> str | None:
    bot = telegram.get_bot()
    if bot is None or c.status == "opted_out":
        return None
    await bot.me()
    return bot.deep_link(c.chat_token)


@router.get("/{token}")
async def get_chat(token: str):
    c = await _by_token(token)
    async with sessionmaker()() as s:
        msgs = (await s.execute(select(Message).where(Message.conversation_id == c.id).order_by(Message.id))).scalars().all()
    sh = c.shipment
    item = (sh.items[0]["name"] if sh and sh.items else "order")
    return {
        "conversation_id": c.id, "brand": c.brand, "item": item, "lang": c.lang, "status": c.status, "awb_tail": c.awb[-4:],
        "messages": [{"id": m.id, "sender": m.sender, "direction": m.direction, "text": m.text, "at": _iso(m.created_at)} for m in msgs],
        "voice_call": c.voice_call or {},
        "telegram_url": await _telegram_url(c),
        "voice": {"prompt": VOICE_PROMPTS.get(c.lang, VOICE_PROMPTS["en"]).format(brand=c.brand, item=item),
                  "options": VOICE_OPTIONS.get(c.lang, VOICE_OPTIONS["en"]),
                  "confirm": VOICE_CONFIRM.get(c.lang, VOICE_CONFIRM["en"]),
                  "speech_lang": {"en": "en-IN", "hinglish": "hi-IN", "hi": "hi-IN", "ta": "ta-IN"}.get(c.lang, "en-IN")},
    }


class Msg(BaseModel):
    text: str


@router.post("/{token}/messages")
async def post_message(token: str, m: Msg):
    c = await _by_token(token)
    if not m.text.strip():
        raise HTTPException(400, "empty")
    if not _rate_ok(token):
        raise HTTPException(429, "Too many messages. Please wait a minute.", headers={"Retry-After": "30"})
    replies = await service.handle_customer_message(c.id, m.text.strip()[:1000], meta={"channel": "webchat"})
    return {"messages": [{"text": r} for r in replies]}


class VoiceReq(BaseModel):
    action: str  # answer | decline | say | hangup
    text: str | None = None


@router.post("/{token}/voice")
async def voice(token: str, v: VoiceReq):
    c = await _by_token(token)
    ctx = Ctx.from_dict(c.ctx)
    if ctx.state == "opted_out":
        return {"messages": [], "status": "blocked"}
    vc = dict(c.voice_call or {})
    replies: list[str] = []
    if v.action == "answer":
        vc["status"] = "in_call"
        # the customer engaged: put the bot back in charge of the conversation
        if ctx.state == "handoff" and ctx.handoff_reason == "no_reply":
            await service.handback(c.id, "voice-bot")
    elif v.action == "decline":
        vc["status"] = "declined"
    elif v.action == "say" and v.text:
        replies = await service.handle_customer_message(c.id, v.text.strip()[:500], meta={"channel": "voice"})
        vc["status"] = "completed" if (await service.load(c.id))[0].status in ("resolved", "opted_out", "closed_abuse") else "in_call"
    elif v.action == "hangup":
        vc["status"] = "completed"
    async with sessionmaker()() as s:
        row = await s.get(Conversation, c.id)
        row.voice_call = vc
        await s.commit()
    await service.record_event(c.tenant, c.awb, c.id, f"voice_{v.action}", {"status": vc.get("status")})
    return {"messages": [{"text": r} for r in replies], "status": vc.get("status")}


@router.get("/{token}/stream")
async def stream(token: str, request: Request):
    c = await _by_token(token)
    topic = f"conv:{c.id}"
    q = bus.subscribe(topic)

    async def gen():
        try:
            yield {"event": "hello", "data": "{}"}
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15)
                    yield {"event": "update", "data": json.dumps(item, ensure_ascii=False)}
                except TimeoutError:
                    yield {"event": "ping", "data": "{}"}
        finally:
            bus.unsubscribe(topic, q)

    return EventSourceResponse(gen())
