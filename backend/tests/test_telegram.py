"""Telegram channel against a fake Bot API: deep-link linking, replies through the same agent and
write path, one owner per chat, STOP, and the bot token never reaching logs."""
import json
import logging

import httpx
import pytest

from app.channels import telegram
from app.privacy.vault import scrub
from tests.test_features import NDR, _start, setup  # noqa: F401 - fixture reuse

TOKEN = "123456789:AAH-fake_token_for_tests_000000000"


class FakeTG:
    def __init__(self):
        self.sent: list[dict] = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        method = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content or b"{}")
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "ndr_test_bot"}})
        if method == "sendMessage":
            self.sent.append(body)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def texts(self, chat_id):
        return [m["text"] for m in self.sent if m["chat_id"] == chat_id]


@pytest.fixture
def tg():
    fake = FakeTG()
    telegram.set_bot(telegram.TelegramBot(TOKEN, transport=httpx.MockTransport(fake.handler)))
    yield fake
    telegram.set_bot(None)


def upd(chat_id, text, lang="en"):
    return {"update_id": 1, "message": {"chat": {"id": chat_id, "type": "private"}, "from": {"language_code": lang}, "text": text}}


async def _token(c, cid):
    return (await c.get(f"/api/ops/conversations/{cid}")).json()["conversation"]["chat_token"]


async def test_deep_link_then_reschedule_over_telegram(setup, tg):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBTG1")
    tok = await _token(c, cid)
    info = (await c.get(f"/api/ops/conversations/{cid}")).json()["telegram"]
    assert info["url"] == f"https://t.me/ndr_test_bot?start={tok}" and info["linked"] is False
    assert (await c.get(f"/api/chat/{tok}")).json()["telegram_url"].endswith(tok)

    await telegram.handle_update(upd(9001, f"/start {tok}"))
    out = tg.texts(9001)
    assert "Connected" in out[0] and len(out) >= 2  # then the opening message we already sent on the web
    await telegram.handle_update(upd(9001, "tomorrow evening"))
    last = tg.sent[-1]
    assert "correct" in last["text"].lower() and last["reply_markup"].get("keyboard")  # Yes/No buttons at the confirm step
    await telegram.handle_update(upd(9001, "Yes, correct"))
    assert len(fake.writes_for("AWBTG1", "reattempt")) == 1
    d = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert d["telegram"]["linked"] and d["conversation"]["channel"] == "telegram"
    assert any(m["meta"].get("channel") == "telegram" for m in d["messages"] if m["direction"] == "in")


async def test_desk_reply_reaches_telegram(setup, tg):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBTG2")
    await telegram.handle_update(upd(9002, f"/start {await _token(c, cid)}"))
    from app.agent import service
    await service.takeover(cid, "fatima")
    await service.agent_send(cid, "fatima", "Hi, this is Fatima from the delivery desk.")
    assert tg.texts(9002)[-1].startswith("Hi, this is Fatima")


async def test_link_belongs_to_first_chat_only(setup, tg):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBTG3")
    tok = await _token(c, cid)
    await telegram.handle_update(upd(9003, f"/start {tok}"))
    await telegram.handle_update(upd(6666, f"/start {tok}"))
    assert "another Telegram account" in tg.texts(6666)[-1]
    await telegram.handle_update(upd(6666, "kal shaam"))  # not linked: just the help text, no agent turn
    assert "link" in tg.texts(6666)[-1].lower()


async def test_unknown_start_and_stickers(setup, tg):  # noqa: F811
    fake, c = setup
    await telegram.handle_update(upd(9004, "/start nope"))
    assert "link" in tg.texts(9004)[-1].lower()
    cid = await _start(c, fake, "AWBTG4")
    await telegram.handle_update(upd(9004, f"/start {await _token(c, cid)}"))
    await telegram.handle_update({"update_id": 2, "message": {"chat": {"id": 9004, "type": "private"}, "sticker": {}}})
    assert "type" in tg.texts(9004)[-1].lower()


async def test_stop_on_telegram_is_final(setup, tg):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBTG5")
    await telegram.handle_update(upd(9005, f"/start {await _token(c, cid)}"))
    await telegram.handle_update(upd(9005, "STOP"))
    assert len(fake.writes_for("AWBTG5", "opt-out")) == 1
    n = len(tg.texts(9005))
    await telegram.handle_update(upd(9005, "kal shaam"))
    await telegram.handle_update(upd(9005, "hello?"))
    assert len(tg.texts(9005)) == n  # nothing more is ever sent


async def test_webhook_needs_secret(setup, tg):  # noqa: F811
    _, c = setup
    assert (await c.post("/api/telegram/webhook/wrong", json=upd(1, "hi"))).status_code == 403
    sec = telegram.webhook_secret(TOKEN)
    assert (await c.post(f"/api/telegram/webhook/{sec}", json=upd(1, "hi"))).status_code == 403  # header missing
    r = await c.post(f"/api/telegram/webhook/{sec}", json=upd(1, "hi"), headers={"X-Telegram-Bot-Api-Secret-Token": sec})
    assert r.status_code == 200


def test_bot_token_is_scrubbed_from_logs(caplog):
    line = f"HTTP Request: POST https://api.telegram.org/bot{TOKEN}/sendMessage \"HTTP/1.1 200 OK\""
    assert TOKEN.split(":")[1] not in scrub(line) and "bot***" in scrub(line)
    with caplog.at_level(logging.INFO):
        logging.getLogger("httpx").info(line)
