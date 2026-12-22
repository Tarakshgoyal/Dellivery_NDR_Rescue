"""NVIDIA NIM (Nemotron) over its OpenAI-compatible chat endpoint, behind a circuit breaker.
All prompts reaching here are already PII-masked."""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field

import httpx

from ..config import Settings, get_settings

log = logging.getLogger("app.llm")


@dataclass
class Provider:
    name: str
    base_url: str
    api_key: str
    model: str
    thinking: bool = False
    failures: int = 0
    open_until: float = 0.0
    calls: int = 0
    ok_calls: int = 0
    last_error: str | None = None
    latencies: list[float] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return bool(self.api_key) and time.monotonic() >= self.open_until

    def trip(self, err: str) -> None:
        self.failures += 1
        self.last_error = err[:200]
        if self.failures >= 3:
            self.open_until = time.monotonic() + min(300, 30 * self.failures)

    def reset(self) -> None:
        self.failures = 0
        self.open_until = 0.0

    def health(self) -> dict:
        lat = sorted(self.latencies[-50:])
        return {
            "name": self.name, "model": self.model, "thinking": self.thinking, "configured": bool(self.api_key),
            "circuit_open": time.monotonic() < self.open_until, "calls": self.calls, "ok_calls": self.ok_calls,
            "p50_ms": int(lat[len(lat) // 2]) if lat else None, "last_error": self.last_error,
        }


@dataclass
class LLMReply:
    text: str
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int

    def json(self) -> dict | None:
        m = re.search(r"\{.*\}", self.text, re.S)
        if not m:
            return None
        try:
            return json.loads(m.group(0))
        except ValueError:
            return None


def build_providers(s: Settings | None = None) -> list[Provider]:
    s = s or get_settings()
    return [Provider("nvidia", s.nvidia_base_url, s.nvidia_api_key, s.nvidia_model, thinking=s.nvidia_thinking)]


async def chat(providers: list[Provider], messages: list[dict], *, timeout_s: float = 15.0, max_tokens: int = 1024) -> LLMReply | None:
    """Return the first good reply or None. Never raises."""
    for p in providers:
        if not p.available:
            continue
        p.calls += 1
        t0 = time.monotonic()
        # temperature 0: classification must be repeatable. The reasoning trace (reasoning_content) is ignored.
        body: dict = {"model": p.model, "messages": messages, "temperature": 0, "max_tokens": max_tokens,
                      "chat_template_kwargs": {"enable_thinking": p.thinking}}
        try:
            async with httpx.AsyncClient(timeout=timeout_s) as c:
                r = await c.post(f"{p.base_url.rstrip('/')}/chat/completions", json=body,
                                 headers={"Authorization": f"Bearer {p.api_key}", "Content-Type": "application/json"})
            if r.status_code >= 400:
                raise RuntimeError(f"http {r.status_code}: {r.text[:120]}")
            data = r.json()
            text = data["choices"][0]["message"].get("content") or ""
            if not text.strip():
                raise RuntimeError("empty answer (reasoning used up max_tokens?)")
            usage = data.get("usage") or {}
            ms = int((time.monotonic() - t0) * 1000)
            p.latencies.append(ms)
            p.ok_calls += 1
            p.reset()
            return LLMReply(text, p.name, p.model, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0), ms)
        except Exception as e:  # noqa: BLE001 - provider failures are expected on free tiers
            p.trip(f"{type(e).__name__}: {e}")
            log.warning("llm provider %s failed: %s", p.name, type(e).__name__)
    return None
