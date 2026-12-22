"""Telegram webhook. The path and the X-Telegram-Bot-Api-Secret-Token header both carry a secret
derived from the bot token, so nobody else can post fake customer messages here."""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Header, HTTPException, Request

from ..channels import telegram

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


@router.post("/webhook/{secret}", include_in_schema=False)
async def webhook(secret: str, request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    bot = telegram.get_bot()
    if bot is None:
        raise HTTPException(404, "telegram is off")
    want = telegram.webhook_secret(bot.token)
    if not (secrets.compare_digest(secret, want) and secrets.compare_digest(x_telegram_bot_api_secret_token or "", want)):
        raise HTTPException(403, "bad secret")
    telegram.dispatch(await request.json())  # answer Telegram at once; the turn runs in the background
    return {"ok": True}


@router.get("/info")
async def info():
    bot = telegram.get_bot()
    return {"enabled": bot is not None, "username": (await bot.me()) if bot else None}
