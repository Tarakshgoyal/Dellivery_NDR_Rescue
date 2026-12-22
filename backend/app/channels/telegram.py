"""Telegram channel: a customer can continue their NDR chat in Telegram.

How a chat gets there: every conversation has an unguessable chat_token. The deep link
https://t.me/<bot>?start=<chat_token> opens the bot, Telegram sends us "/start <chat_token>",
and we link that Telegram chat to the conversation (first come only: a forwarded link can't take
over someone else's chat). From then on:

* inbound text runs through the same service.handle_customer_message as the web chat and the
  eval hooks (same lock, same orchestrator, same idempotent write path);
* every outbound message for that conversation (bot replies, the one reminder, desk replies)
  is delivered from service._persist_messages, so nothing has a second code path;
* STOP works exactly as on the web: the agent opts the customer out and sends nothing after.

Only the Telegram chat_id is stored. Message text never goes into logs, and the bot token is
scrubbed from httpx's request logs (privacy.vault.TG_TOKEN).

Transport: a webhook when the API has a public URL (Render sets RENDER_EXTERNAL_URL), otherwise
long polling, which works on a laptop with no tunnel.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from typing import Any

import httpx
from sqlalchemy import select

from ..config import get_settings
from ..db.models import Conversation, Message, TelegramLink
from ..db.session import sessionmaker

log = logging.getLogger("app.telegram")
API = "https://api.telegram.org"

TEXT = {
    "help": {
        "en": "Hi! I'm the delivery assistant. Please open the link from your delivery message to continue your chat here.",
        "hinglish": "Namaste! Main delivery assistant hoon. Chat yahan jaari rakhne ke liye apne delivery message wala link kholiye.",
        "hi": "नमस्ते! मैं डिलीवरी असिस्टेंट हूँ। यहाँ चैट जारी रखने के लिए अपने डिलीवरी मैसेज वाला लिंक खोलिए।",
        "ta": "வணக்கம்! நான் டெலிவரி உதவியாளர். இங்கே உரையாடலைத் தொடர, உங்கள் டெலிவரி செய்தியில் உள்ள இணைப்பைத் திறக்கவும்.",
    },
    "linked": {
        "en": "Connected. You can reply here now.",
        "hinglish": "Jud gaye. Ab aap yahin jawab de sakte hain.",
        "hi": "जुड़ गए। अब आप यहीं जवाब दे सकते हैं।",
        "ta": "இணைக்கப்பட்டது. இனி இங்கேயே பதில் அனுப்பலாம்.",
    },
    "taken": {
        "en": "This chat is already open in another Telegram account. Please use the link from your own delivery message.",
        "hinglish": "Yeh chat pehle se kisi aur Telegram account mein khuli hai. Kripya apne delivery message wala link use kijiye.",
        "hi": "यह चैट पहले से किसी और टेलीग्राम अकाउंट में खुली है। कृपया अपने डिलीवरी मैसेज वाला लिंक इस्तेमाल कीजिए।",
        "ta": "இந்த உரையாடல் ஏற்கனவே வேறு டெலிகிராம் கணக்கில் திறக்கப்பட்டுள்ளது. உங்கள் டெலிவரி செய்தியில் உள்ள இணைப்பைப் பயன்படுத்துங்கள்.",
    },
    "text_only": {
        "en": "Sorry, I can only read text messages. Please type your answer.",
        "hinglish": "Maaf kijiye, main sirf text message padh sakta hoon. Kripya jawab type kijiye.",
        "hi": "माफ़ कीजिए, मैं सिर्फ़ टेक्स्ट मैसेज पढ़ सकता हूँ। कृपया जवाब टाइप कीजिए।",
        "ta": "மன்னிக்கவும், உரைச் செய்திகளை மட்டுமே படிக்க முடியும். பதிலைத் தட்டச்சு செய்யுங்கள்.",
    },
    "slow_down": {
        "en": "Too many messages. Please wait a minute.",
        "hinglish": "Bahut saare messages. Kripya ek minute rukiye.",
        "hi": "बहुत सारे मैसेज। कृपया एक मिनट रुकिए।",
        "ta": "அதிக செய்திகள். ஒரு நிமிடம் காத்திருக்கவும்.",
    },
}
CONFIRM_KEYS = {"en": ["Yes, correct", "No, change it"], "hinglish": ["Haan, sahi hai", "Nahi, badalna hai"],
                "hi": ["हाँ, सही है", "नहीं, बदलना है"], "ta": ["ஆம், சரி", "இல்லை, மாற்ற வேண்டும்"]}


def _t(key: str, lang: str | None) -> str:
    d = TEXT[key]
    return d.get(lang or "en", d["en"])


def webhook_secret(token: str) -> str:
    """Path + header secret derived from the bot token: only Telegram can call our webhook."""
    return hashlib.sha256(("tg-webhook:" + token).encode()).hexdigest()[:40]


class TelegramBot:
    def __init__(self, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self.token = token
        self.http = httpx.AsyncClient(base_url=f"{API}/bot{token}/", timeout=httpx.Timeout(35.0, connect=10.0), transport=transport)
        self.username: str | None = None
        self._chat_locks: dict[int, asyncio.Lock] = {}

    async def call(self, method: str, **params: Any) -> Any:
        r = await self.http.post(method, json={k: v for k, v in params.items() if v is not None})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if not body.get("ok"):
            raise RuntimeError(f"telegram {method} failed: {r.status_code} {body.get('description', '')}")
        return body.get("result")

    async def me(self) -> str | None:
        if self.username is None:
            try:
                self.username = (await self.call("getMe")).get("username")
            except Exception as e:  # noqa: BLE001
                log.warning("telegram getMe failed: %s", e)
        return self.username

    def deep_link(self, chat_token: str) -> str | None:
        return f"https://t.me/{self.username}?start={chat_token}" if self.username else None

    async def send(self, chat_id: int, text: str, keyboard: list[str] | None = None) -> None:
        markup = ({"keyboard": [[{"text": k} for k in keyboard]], "one_time_keyboard": True, "resize_keyboard": True}
                  if keyboard else {"remove_keyboard": True})
        lock = self._chat_locks.setdefault(chat_id, asyncio.Lock())
        async with lock:  # keep messages to one chat in order
            for attempt in range(3):
                try:
                    await self.call("sendMessage", chat_id=chat_id, text=text[:4096], reply_markup=markup,
                                    link_preview_options={"is_disabled": True})
                    return
                except Exception as e:  # noqa: BLE001
                    if attempt == 2:
                        log.warning("telegram send failed after retries: %s", e)
                        return
                    await asyncio.sleep(0.5 * (attempt + 1))

    async def close(self) -> None:
        await self.http.aclose()


_bot: TelegramBot | None = None
_injected = False


def get_bot() -> TelegramBot | None:
    global _bot
    if _injected:
        return _bot
    tok = get_settings().telegram_bot
    if not tok or get_settings().telegram_mode == "off":
        return None
    if _bot is None or _bot.token != tok:
        _bot = TelegramBot(tok)
    return _bot


def set_bot(bot: TelegramBot | None) -> None:
    """Tests inject a bot with a fake transport."""
    global _bot, _injected
    _bot, _injected = bot, bot is not None


# ------------------------------------------------------------------ links
async def link_for(conv_id: str) -> TelegramLink | None:
    async with sessionmaker()() as s:
        return await s.get(TelegramLink, conv_id)


async def _conv_for_chat(chat_id: int) -> Conversation | None:
    """The most recently linked conversation for this Telegram chat."""
    async with sessionmaker()() as s:
        link = (await s.execute(select(TelegramLink).where(TelegramLink.chat_id == chat_id)
                                .order_by(TelegramLink.linked_at.desc()))).scalars().first()
        return await s.get(Conversation, link.conversation_id) if link else None


async def deliver(conv_id: str, texts: list[str]) -> None:
    """Called for every outbound message of every conversation; a no-op unless it is linked to Telegram."""
    bot = get_bot()
    if bot is None or not texts:
        return
    link = await link_for(conv_id)
    if link is None:
        return
    async with sessionmaker()() as s:
        c = await s.get(Conversation, conv_id)
        status, lang = (c.status, c.lang) if c else ("", "en")
    keys = CONFIRM_KEYS.get(lang, CONFIRM_KEYS["en"]) if status == "confirming" else None
    for i, t in enumerate(texts):
        await bot.send(link.chat_id, t, keyboard=keys if i == len(texts) - 1 else None)


# ------------------------------------------------------------------ inbound
async def handle_update(update: dict) -> None:
    from ..agent import service  # late import: service imports this module
    from ..api.chat import _rate_ok

    bot = get_bot()
    msg = update.get("message") or update.get("edited_message")
    if bot is None or not msg or (msg.get("chat") or {}).get("type") != "private":
        return
    chat_id = int(msg["chat"]["id"])
    text = (msg.get("text") or "").strip()
    user_lang = (msg.get("from") or {}).get("language_code", "")
    guess = "hinglish" if user_lang == "hi" else ("ta" if user_lang == "ta" else "en")

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        token = parts[1].strip() if len(parts) > 1 else ""
        if not token:
            conv = await _conv_for_chat(chat_id)
            if conv is None:
                await bot.send(chat_id, _t("help", guess))
                return
            async with sessionmaker()() as s:  # already linked: repeat the last thing we said
                last = (await s.execute(select(Message).where(Message.conversation_id == conv.id, Message.direction == "out")
                                        .order_by(Message.id.desc()))).scalars().first()
            await bot.send(chat_id, last.text if last else _t("linked", conv.lang))
            return
        await _link(bot, chat_id, token, guess, service)
        return

    conv = await _conv_for_chat(chat_id)
    if conv is None:
        await bot.send(chat_id, _t("help", guess))
        return
    if not text:
        if conv.status not in ("opted_out", "closed_abuse"):
            await bot.send(chat_id, _t("text_only", conv.lang))
        return
    if not _rate_ok(conv.chat_token):
        await bot.send(chat_id, _t("slow_down", conv.lang))
        return
    # replies are delivered by service._persist_messages -> deliver(), like every other outbound message
    await service.handle_customer_message(conv.id, text[:1000], meta={"channel": "telegram"})


async def _link(bot: TelegramBot, chat_id: int, token: str, guess: str, service) -> None:
    async with sessionmaker()() as s:
        conv = (await s.execute(select(Conversation).where(Conversation.chat_token == token[:40]))).scalars().first()
        if conv is None:
            await bot.send(chat_id, _t("help", guess))
            return
        link = await s.get(TelegramLink, conv.id)
        if link is not None and link.chat_id != chat_id:
            await bot.send(chat_id, _t("taken", conv.lang))
            await service.record_event(conv.tenant, conv.awb, conv.id, "telegram_link_refused", {})
            return
        fresh = link is None
        if fresh:
            s.add(TelegramLink(conversation_id=conv.id, chat_id=chat_id))
            conv.channel = "telegram"
        await s.commit()
        msgs = (await s.execute(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id))).scalars().all()
        conv_id, tenant, awb, lang, status = conv.id, conv.tenant, conv.awb, conv.lang, conv.status
    if fresh:
        await service.record_event(tenant, awb, conv_id, "telegram_linked", {})
    if status in ("opted_out",):
        return  # STOP is final on every channel
    # bring the customer up to date: what we said since their last message (usually just the opening)
    tail: list[str] = []
    for m in reversed(msgs):
        if m.direction == "in":
            break
        tail.insert(0, m.text)
    await bot.send(chat_id, _t("linked", lang))
    if tail:
        await deliver(conv_id, tail[-3:])


_chains: dict[int, asyncio.Task] = {}


def dispatch(update: dict) -> asyncio.Task:
    """Handle an update in the background: chats run in parallel (a slow TMS write for one customer
    doesn't hold up the others) while messages from the same chat stay in order."""
    chat_id = int(((update.get("message") or update.get("edited_message") or {}).get("chat") or {}).get("id") or 0)
    prev = _chains.get(chat_id)

    async def run():
        if prev is not None:
            try:
                await prev
            except Exception:  # noqa: BLE001
                pass
        try:
            await handle_update(update)
        except Exception:  # noqa: BLE001 - one bad update must not break the chain
            log.exception("telegram update failed")
        finally:
            if _chains.get(chat_id) is task:
                _chains.pop(chat_id, None)

    task = asyncio.create_task(run())
    _chains[chat_id] = task
    return task


# ------------------------------------------------------------------ transport
def public_base() -> str:
    st = get_settings()
    return (st.telegram_webhook_base or os.environ.get("RENDER_EXTERNAL_URL", "")).rstrip("/")


async def start() -> asyncio.Task | None:
    """Set up the webhook, or start long polling. Returns the polling task, if any."""
    bot = get_bot()
    if bot is None:
        return None
    await bot.me()
    mode, base = get_settings().telegram_mode, public_base()
    if mode == "webhook" or (mode == "auto" and base):
        if not base:
            log.warning("TELEGRAM_MODE=webhook but no public URL (TELEGRAM_WEBHOOK_BASE)")
            return None
        sec = webhook_secret(bot.token)
        try:
            await bot.call("setWebhook", url=f"{base}/api/telegram/webhook/{sec}", secret_token=sec,
                           allowed_updates=["message", "edited_message"], drop_pending_updates=False)
            log.info("telegram webhook set for @%s", bot.username)
        except Exception as e:  # noqa: BLE001
            log.warning("telegram setWebhook failed: %s", e)
        return None
    return asyncio.create_task(_poll(bot, force=(mode == "polling")))


async def _poll(bot: TelegramBot, force: bool) -> None:
    try:
        info = await bot.call("getWebhookInfo")
        if info.get("url"):
            if not force:  # a deployed copy owns this bot: don't steal its updates
                log.warning("telegram bot has a webhook (%s...); local polling skipped. Set TELEGRAM_MODE=polling to take it over",
                            info["url"][:30])
                return
            await bot.call("deleteWebhook")
    except Exception as e:  # noqa: BLE001
        log.warning("telegram webhook check failed: %s", e)
    log.info("telegram long polling as @%s", bot.username)
    offset = 0
    while True:
        try:
            updates = await bot.call("getUpdates", offset=offset, timeout=25, allowed_updates=["message", "edited_message"])
            for u in updates or []:
                offset = max(offset, int(u["update_id"]) + 1)
                dispatch(u)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("telegram polling error: %s", e)
            await asyncio.sleep(5)
