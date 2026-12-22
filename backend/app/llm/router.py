"""ModelRouter: decides which tier answers when the rule tier is unsure.

modes
  teacher_only    rules -> LLM teacher
  laya_gated      rules -> Laya (auto route only) -> LLM teacher        [default, eval]
  student_routed  rules -> Laya (auto + review)   -> LLM teacher
  shadow          rules -> LLM teacher; Laya scores every turn for telemetry only
The router only ever fills the *intent* and date/slot fields. Addresses are never sent to
an LLM: address turns are parsed locally.
"""
from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from ..config import get_settings
from ..nlu import dates as dates_mod
from ..nlu.intents import NLUResult
from ..nlu.laya.model import get_laya
from ..privacy.vault import mask
from .providers import build_providers, chat

log = logging.getLogger("app.router")
MODES = ("teacher_only", "laya_gated", "student_routed", "shadow")
INTENTS = ["reattempt", "prepaid", "rto", "address", "opt_out", "abuse", "promise_ask", "offtopic", "affirm", "deny", "want", "human"]

SYSTEM = (
    "You label ONE customer message from a delivery-rescue chat in India (English, Hindi, Hinglish or Tamil). "
    "The courier failed to deliver a cash-on-delivery order. Reply with JSON only: "
    '{"intent": one of ' + "|".join(INTENTS) + ' or "unknown", "day_offset": 0-3 or null (days from today the customer wants delivery), '
    '"slot": "morning"|"afternoon"|"evening"|null, "confidence": 0..1}. '
    "Definitions: reattempt=wants delivery again at some time; prepaid=wants to pay online/UPI/link; rto=does not want it / never ordered / cancel; "
    "address=giving or correcting an address; opt_out=wants no more messages; abuse=insults; promise_ask=asks discount/refund/free delivery; "
    "offtopic=unrelated question; affirm=yes/correct; deny=no/incorrect; want=wants the order but gave no time; human=wants a person. "
    "Negations matter: 'don't cancel' is not rto. Placeholders like [PHONE_1] are redacted data."
)


class Telemetry:
    def __init__(self) -> None:
        self.tier_counts: Counter = Counter()
        self.laya_routes: Counter = Counter()
        self.shadow_total = 0
        self.shadow_agree = 0
        self.llm_calls = 0
        self.llm_failures = 0
        self.llm_cost_inr = 0.0
        self.llm_tokens_in = 0
        self.llm_tokens_out = 0

    def snapshot(self) -> dict:
        tot = sum(self.tier_counts.values()) or 1
        return {
            "tier_counts": dict(self.tier_counts),
            "tier_share": {k: round(v / tot, 3) for k, v in self.tier_counts.items()},
            "laya_routes": dict(self.laya_routes),
            "shadow_agreement": round(self.shadow_agree / self.shadow_total, 3) if self.shadow_total else None,
            "shadow_samples": self.shadow_total,
            "llm_calls": self.llm_calls, "llm_failures": self.llm_failures,
            "llm_cost_inr": round(self.llm_cost_inr, 4), "llm_tokens_in": self.llm_tokens_in, "llm_tokens_out": self.llm_tokens_out,
        }


class ModelRouter:
    def __init__(self) -> None:
        s = get_settings()
        self.mode = s.router_mode if s.router_mode in MODES else "laya_gated"
        self.providers = build_providers(s)
        self.telemetry = Telemetry()
        self.on_llm_call: Callable[[dict], Awaitable[None]] | None = None

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(mode)
        self.mode = mode

    def health(self) -> dict:
        lay = get_laya()
        return {
            "mode": self.mode, "modes": list(MODES),
            "providers": [p.health() for p in self.providers],
            "laya": {"loaded": lay is not None, "version": lay.version if lay else None, "threshold": lay.threshold if lay else None,
                     "meta": (lay.meta if lay else {})},
            "telemetry": self.telemetry.snapshot(),
        }

    def record_rules(self, text: str, intent: str) -> None:
        self.telemetry.tier_counts["rules"] += 1
        if self.mode == "shadow":
            lay = get_laya()
            if lay and intent != "unknown":
                pred = lay.predict(text)
                self.telemetry.shadow_total += 1
                self.telemetry.shadow_agree += int(pred.intent == intent)

    async def classify(self, text: str, nlu: NLUResult, *, context: dict[str, Any], names: list[str], address_parts: list[str],
                       conversation_id: str | None = None) -> NLUResult | None:
        lay = get_laya() if self.mode != "teacher_only" else None
        if lay is not None:
            pred = lay.predict(text)
            self.telemetry.laya_routes[pred.route] += 1
            accept = pred.route == "auto" or (self.mode == "student_routed" and pred.route == "review")
            if self.mode == "shadow":
                accept = False
            # Laya never takes irreversible/closing decisions on its own: opt-out writes to the TMS
            # immediately and abuse ends the chat, so those stay with the rules or a confident teacher.
            if pred.intent in ("opt_out", "abuse") and pred.confidence < 0.9:
                accept = False
            if accept and pred.intent != "address":
                self.telemetry.tier_counts["laya"] += 1
                return _apply(nlu, pred.intent, pred.confidence, "laya", text)
        if not self.providers or not any(p.available for p in self.providers):
            self.telemetry.tier_counts["none"] += 1
            return None
        masked, _ = mask(text, names=names, address_parts=address_parts)
        user = f"Context: failure_reason={context.get('reason')}, conversation_state={context.get('state')}, last_question={context.get('asked')}.\nMessage: {masked}"
        s = get_settings()
        t0 = time.monotonic()
        rep = await chat(self.providers, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}], timeout_s=s.llm_timeout_s, max_tokens=s.llm_max_tokens)
        self.telemetry.llm_calls += 1
        if rep is None:
            self.telemetry.llm_failures += 1
            self.telemetry.tier_counts["none"] += 1
            return None
        cost = rep.prompt_tokens / 1000 * s.llm_inr_per_1k_input + rep.completion_tokens / 1000 * s.llm_inr_per_1k_output
        self.telemetry.llm_cost_inr += cost
        self.telemetry.llm_tokens_in += rep.prompt_tokens
        self.telemetry.llm_tokens_out += rep.completion_tokens
        if self.on_llm_call:
            try:
                await self.on_llm_call({"conversation_id": conversation_id, "provider": rep.provider, "model": rep.model, "purpose": "classify",
                                        "prompt_tokens": rep.prompt_tokens, "completion_tokens": rep.completion_tokens,
                                        "latency_ms": int((time.monotonic() - t0) * 1000), "ok": True, "cost_inr": cost})
            except Exception:  # noqa: BLE001
                pass
        data = rep.json() or {}
        intent = str(data.get("intent") or "unknown")
        conf = float(data.get("confidence") or 0.7)
        if intent not in INTENTS or conf < 0.55:
            self.telemetry.tier_counts["none"] += 1
            return None
        if intent == "opt_out" and conf < 0.8:
            return None
        self.telemetry.tier_counts["llm"] += 1
        out = _apply(nlu, intent, conf, f"llm:{rep.provider}", text)
        if intent == "reattempt":
            off = data.get("day_offset")
            if isinstance(off, int) and 0 <= off <= 3 and out.day_offset is None and out.weekday is None:
                out.day_offset = off
            if data.get("slot") in ("morning", "afternoon", "evening") and not out.slot:
                out.slot = data["slot"]
        return out


def _apply(nlu: NLUResult, intent: str, conf: float, tier: str, text: str) -> NLUResult:
    out = replace(nlu, intent=intent, confidence=conf, tier=tier)
    out.affirm = intent == "affirm" or (out.affirm and intent not in ("deny",))
    out.deny = intent == "deny"
    out.rto = intent == "rto"
    out.prepaid = intent == "prepaid"
    out.offtopic = intent == "offtopic"
    out.opt_out = intent == "opt_out"
    out.want = intent in ("want", "reattempt") or out.want
    if intent == "reattempt" and not out.has_date_or_slot:
        ds = dates_mod.parse(text)
        out.day_offset, out.slot = ds.offset, ds.slot
        if not out.has_date_or_slot:
            out.intent = "want"
    if intent == "abuse":
        out.abuse = out.abuse or "model"
    if intent == "promise_ask":
        out.promise_ask = out.promise_ask or "model"
    return out


_router: ModelRouter | None = None


def get_router() -> ModelRouter:
    global _router
    if _router is None:
        _router = ModelRouter()
    return _router
