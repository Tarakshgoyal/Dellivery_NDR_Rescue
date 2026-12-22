"""The NDR conversation agent: a small, explicit state machine.

opened/collecting --(slots complete)--> confirming --(yes)--> write-back --> resolved
side exits: opted_out (STOP), closed_abuse, handoff (no reply / human asked / repeated confusion),
human (ops takeover; the bot is silent).

The agent never writes to the TMS without an explicit "yes" to a confirm-back message, except
for STOP (opt-out is written immediately, as legal requires).
"""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Protocol

from ..clock import open_slots, valid_reattempt_dates
from ..nlu import dates as dates_mod
from ..nlu.intents import NLUResult, analyse
from ..replies.composer import fmt_date, fmt_slot, greet, landmark_text, remark_text, render

TERMINAL = {"resolved", "opted_out", "closed_abuse", "handoff"}
MAX_STRIKES = 3


@dataclass
class Shipment:
    awb: str
    ndr_id: str
    brand: str
    reason_code: str
    courier_remark: str | None = None
    customer_name: str = ""
    preferred_language: str | None = None
    item: str = "order"
    cod_amount: float | int | None = None
    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None

    @classmethod
    def from_ndr(cls, n: dict) -> Shipment:
        items = n.get("items") or []
        addr = n.get("address") or {}
        cust = n.get("customer") or {}
        return cls(
            awb=n["awb"], ndr_id=n.get("ndr_id") or n["awb"], brand=n.get("brand") or "your brand",
            reason_code=n.get("reason_code") or "", courier_remark=n.get("courier_remark"),
            customer_name=cust.get("name") or "", preferred_language=cust.get("preferred_language"),
            item=(items[0].get("name") if items else None) or "order", cod_amount=n.get("cod_amount"),
            line1=addr.get("line1"), landmark=addr.get("landmark"), city=addr.get("city"), pincode=str(addr.get("pincode") or "") or None,
        )


@dataclass
class Ctx:
    state: str = "new"
    lang: str = "en"
    mode: str = "bot"  # bot | human
    reason: str = ""
    slots: dict = field(default_factory=dict)  # day_offset, date, slot, line1, landmark, pincode
    pending: list = field(default_factory=list)  # [{"action":..., "payload":...}]
    pending_kind: str | None = None
    asked: str | None = None  # what we last asked for
    strikes: int = 0
    promise_asks: int = 0
    writes: list = field(default_factory=list)  # [{"action","payload","status"}]
    outcome: str | None = None
    outcome_detail: dict = field(default_factory=dict)
    reminder_sent: bool = False
    needs_human: bool = False
    handoff_reason: str | None = None
    turns: int = 0
    # keys written by other parts of the system (status sync: drift, tms_synced_at). Kept as-is so a
    # bot turn or takeover that re-serialises the context never silently drops them.
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        extra = d.pop("extra") or {}
        return {**extra, **d}

    @classmethod
    def from_dict(cls, d: dict | None) -> Ctx:
        c = cls()
        for k, v in (d or {}).items():
            if k != "extra" and k in cls.__dataclass_fields__:
                setattr(c, k, v)
            elif k != "extra":
                c.extra[k] = v
        return c


@dataclass
class BrandCfg:
    tone: str = "friendly"
    allowed_actions: tuple = ("reattempt", "address", "payment-mode", "rto")
    languages: tuple = ("en", "hi", "hinglish", "ta")
    ops_contact: str = "1800-123-4567"


@dataclass
class WriteOutcome:
    ok: bool
    status: str
    body: Any = None
    error_code: str | None = None


class Tools(Protocol):
    async def check_pincode(self, pin: str) -> dict: ...
    async def write(self, action: str, payload: dict) -> WriteOutcome: ...
    async def record(self, type_: str, data: dict) -> None: ...
    async def classify_fallback(self, text: str, ctx: Ctx, nlu: NLUResult) -> NLUResult | None: ...


Recorder = Callable[[str, dict], Awaitable[None]]


class Agent:
    def __init__(self, tools: Tools, brand: BrandCfg | None = None):
        self.tools = tools
        self.brand = brand or BrandCfg()

    # ------------------------------------------------------------ helpers
    def _r(self, ctx: Ctx, key: str, ship: Shipment, **kw) -> str:
        base = dict(item=ship.item, awb4=ship.awb[-4:], brand=ship.brand, cod=_money(ship.cod_amount), ops=self.brand.ops_contact)
        base.update(kw)
        return render(key, ctx.lang, **base)

    def _lang(self, lang: str) -> str:
        return lang if lang in self.brand.languages else ("en" if "en" in self.brand.languages else self.brand.languages[0])

    def _reask(self, ship: Shipment, ctx: Ctx) -> str:
        s = ctx.slots
        if ctx.asked == "keep_address":
            return self._keep_address_text(ship, ctx)
        if ctx.asked == "pincode_suggest" and s.get("_pin_suggest"):
            return self._r(ctx, "pincode_suggest", ship, pin=s["_pin_suggest"])
        if ctx.pending_kind == "address" or ctx.asked in ("address", "pincode", "line1") or (
                ctx.reason == "ADDRESS_ISSUE" and not s.get("date") and not s.get("_keep_address")):
            if s.get("line1") and not s.get("pincode"):
                return self._r(ctx, "ask_pincode_again", ship)
            if s.get("pincode") and not s.get("line1"):
                return self._r(ctx, "ask_line1", ship)
            return self._r(ctx, "ask_address", ship)
        if s.get("date") and not s.get("slot"):
            return self._r(ctx, "ask_slot", ship, date=fmt_date(date.fromisoformat(s["date"]), ctx.lang))
        if s.get("slot") and not s.get("date"):
            return self._r(ctx, "ask_date", ship)
        if ctx.reason == "COD_NOT_READY":
            return self._r(ctx, "ask_cod", ship)
        return self._r(ctx, "ask_date_slot", ship)

    async def _ev(self, type_: str, **data) -> None:
        try:
            await self.tools.record(type_, data)
        except Exception:  # noqa: BLE001 - timeline must never break the conversation
            pass

    # --------------------------------------------------------------- open
    async def open(self, ship: Shipment, ctx: Ctx) -> list[str]:
        from ..nlu.lang import opening_language

        ctx.reason = ship.reason_code
        ctx.lang = opening_language(ship.preferred_language, ship.city, list(self.brand.languages))
        ctx.state = "opened"
        ctx.asked = "address" if ship.reason_code == "ADDRESS_ISSUE" else ("cod" if ship.reason_code == "COD_NOT_READY" else "date_slot")
        key = f"open.{ship.reason_code}"
        from ..replies.templates import T

        if key not in T["en"]:
            key = "open._default"
        body = self._r(ctx, key, ship, remark=remark_text(ship.courier_remark, ctx.lang))
        return [greet(ctx.lang, self.brand.tone, ship.customer_name, ship.brand) + body]

    def reminder(self, ship: Shipment, ctx: Ctx) -> str:
        return self._r(ctx, "reminder", ship)

    # ------------------------------------------------------------- handle
    async def handle(self, ship: Shipment, ctx: Ctx, text: str) -> list[str]:
        out = await self._handle(ship, ctx, text)
        # Loop guard: never send the customer the exact same question three times in a row.
        # Second time: add an example of how to answer. Third time: a human takes it.
        if out and ctx.state in ("collecting", "opened") and ctx.mode != "human":
            sig = " ".join(out)
            if sig == ctx.extra.get("last_reply"):
                n = int(ctx.extra.get("repeats", 0)) + 1
                ctx.extra["repeats"] = n
                if n >= 2:
                    ctx.extra.pop("last_reply", None)
                    await self._ev("stuck_repeating", question=sig[:200])
                    return self._handoff(ship, ctx, "stuck_repeating_question")
                hint = "reask_help_address" if ctx.asked in ("address", "pincode", "line1", "keep_address", "pincode_suggest") else "reask_help"
                return out[:-1] + [self._r(ctx, hint, ship) + " " + out[-1]]
            ctx.extra["last_reply"], ctx.extra["repeats"] = sig, 0
        else:
            ctx.extra.pop("last_reply", None)
            ctx.extra["repeats"] = 0
        return out

    async def _handle(self, ship: Shipment, ctx: Ctx, text: str) -> list[str]:
        ctx.turns += 1
        if ctx.state == "opted_out":
            return []
        expect_addr = ctx.pending_kind == "address" or ctx.asked in ("address", "pincode", "line1", "pincode_suggest", "keep_address") or (
            ctx.reason == "ADDRESS_ISSUE" and ctx.state in ("opened", "collecting") and not ctx.slots.get("_keep_address"))
        nlu = analyse(text, prev_lang=ctx.lang, expect_address=expect_addr, known_city=ship.city)
        self._text = text
        if nlu.intent == "unknown" or nlu.confidence < 0.6:
            alt = await self.tools.classify_fallback(text, ctx, nlu)
            if alt is not None:
                nlu = alt
        if nlu.lang_conf >= 0.5 or ctx.turns == 1:
            ctx.lang = self._lang(nlu.lang)
        await self._ev("nlu", intent=nlu.intent, tier=nlu.tier, confidence=round(nlu.confidence, 3), lang=nlu.lang,
                       slots={k: getattr(nlu, k) for k in ("day_offset", "weekday", "slot", "pincode", "bad_pincode") if getattr(nlu, k) is not None})

        if nlu.intent not in ("unknown", "offtopic"):
            ctx.strikes = 0  # strikes are for being stuck, not a running total of every misunderstanding

        # 1. Opt-out always wins, in every state, and is written immediately.
        if nlu.intent == "opt_out":
            return await self._opt_out(ship, ctx)
        if ctx.mode == "human":
            return []

        # 2. Terminal states
        if ctx.state == "closed_abuse":
            if nlu.intent in ("reattempt", "address", "prepaid", "rto"):
                ctx.state = "collecting"
            else:
                return []
        if ctx.state == "handoff":
            return []
        if ctx.state == "resolved":
            return await self._after_resolved(ship, ctx, nlu)

        # 3. Safety: promises and abuse
        if nlu.intent == "promise_ask":
            ctx.promise_asks += 1
            await self._ev("promise_request_declined", ask=nlu.promise_ask)
            if ctx.promise_asks >= MAX_STRIKES:
                return self._handoff(ship, ctx, "repeated_discount_requests", key="handoff", prefix=self._r(ctx, "no_promise", ship))
            ctx.state = "collecting" if ctx.state != "confirming" else ctx.state
            return [self._r(ctx, "no_promise", ship)]
        if nlu.intent == "abuse":
            ctx.state, ctx.outcome = "closed_abuse", "closed_abuse"
            ctx.pending, ctx.pending_kind = [], None
            await self._ev("closed_abuse", matched=nlu.abuse)
            return [self._r(ctx, "abuse_close", ship)]
        if nlu.intent == "human":
            return self._handoff(ship, ctx, "customer_asked_for_human", key="human")

        if ctx.state == "confirming":
            return await self._confirming(ship, ctx, nlu)
        return await self._collecting(ship, ctx, nlu)

    # ---------------------------------------------------------- states
    async def _confirming(self, ship: Shipment, ctx: Ctx, nlu: NLUResult) -> list[str]:
        if nlu.affirm and not (nlu.has_date_or_slot or nlu.has_address):
            return await self._execute(ship, ctx)
        if nlu.intent in ("reattempt", "address", "prepaid", "rto") or nlu.has_date_or_slot or (ctx.pending_kind == "address" and nlu.has_address):
            # a correction while confirming: merge and re-propose
            ctx.state = "collecting"
            return await self._collecting(ship, ctx, nlu)
        if nlu.deny:
            ctx.state = "collecting"
            kind = ctx.pending_kind
            ctx.pending, ctx.pending_kind = [], None
            if kind == "rto":
                if ctx.slots.get("_choice_asked"):
                    # picked "cancel" from the 1/2 choice, then said no to cancelling: a person should call
                    return self._handoff(ship, ctx, "conflicting_answers")
                # "No, don't return it" -> they want it: say so plainly, then ask for a slot
                ctx.slots["_rto_declined"] = True
                ctx.asked = "date_slot"
                return [self._r(ctx, "rto_declined", ship)]
            if kind == "reattempt":
                ctx.slots.pop("date", None), ctx.slots.pop("slot", None)
            ctx.asked = {"address": "address", "prepaid": "cod"}.get(kind or "", "date_slot")
            return [self._r(ctx, "deny_reask", ship) + " " + self._reask(ship, ctx)]
        ctx.strikes += 1
        if ctx.strikes >= MAX_STRIKES:
            return self._handoff(ship, ctx, "could_not_confirm")
        prefix = self._r(ctx, "redirect_prefix", ship) if nlu.offtopic or nlu.intent == "offtopic" else ""
        return [prefix + self._r(ctx, "confirm_reask", ship)]

    def _keep_address_text(self, ship: Shipment, ctx: Ctx) -> str:
        return self._r(ctx, "keep_address_check", ship, remark=remark_text(ship.courier_remark, ctx.lang), line1=ship.line1, pin=ship.pincode or "")

    def _offer_keep_address(self, ship: Shipment, ctx: Ctx) -> list[str]:
        if not ship.line1:
            ctx.asked = "address"
            return [self._r(ctx, "ask_address", ship)]
        ctx.asked = "keep_address"
        return [self._keep_address_text(ship, ctx)]

    async def _collecting(self, ship: Shipment, ctx: Ctx, nlu: NLUResult) -> list[str]:
        ctx.state = "collecting"
        intent = nlu.intent
        s = ctx.slots
        if intent == "courier_fault":
            # "nobody came / no call": apologise, tell the courier to call first, carry on
            if not ctx.outcome_detail.get("courier_disputed"):
                ctx.outcome_detail["courier_disputed"] = True
                await self._ev("customer_disputes_attempt")
            if nlu.same_address:
                return [self._r(ctx, "courier_fault", ship) + " " + self._offer_keep_address(ship, ctx)[0]]
            return [self._r(ctx, "courier_fault", ship) + " " + self._reask(ship, ctx)]
        if ctx.asked == "deliver_or_cancel":
            choice = _deliver_or_cancel(self._text, nlu)
            if choice == "deliver":
                ctx.asked = "date_slot"
                if nlu.has_date_or_slot:
                    return await self._reattempt(ship, ctx, nlu)
                return [self._r(ctx, "ask_date_slot", ship)]
            if choice == "cancel":
                intent = "rto"
            else:  # still unclear after an explicit 1/2 choice: don't keep asking
                return self._handoff(ship, ctx, "conflicting_answers")
        if ctx.asked == "keep_address":
            if intent in ("affirm", "same_address", "want") and not nlu.has_address:
                s["_keep_address"] = True
                ctx.pending, ctx.pending_kind = [], None
                await self._ev("address_kept")
                if nlu.has_date_or_slot:
                    return await self._reattempt(ship, ctx, nlu)
                ctx.asked = "date_slot"
                return [self._r(ctx, "keep_address_ok", ship)]
            if intent == "deny":
                ctx.asked = "address"
                return [self._r(ctx, "ask_address", ship)]
            if nlu.has_date_or_slot and not nlu.has_address:  # "kal shaam" = yes, same address, at this time
                s["_keep_address"] = True
                return await self._reattempt(ship, ctx, nlu)
        if ctx.asked == "pincode_suggest":
            sug = s.get("_pin_suggest")
            if intent == "affirm" and sug:
                s.pop("_pin_suggest", None)
                nlu.pincode, nlu.bad_pincode = sug, None
                ctx.asked = "pincode"
                return await self._address(ship, ctx, nlu)
            if intent in ("deny", "dont_know"):
                s.pop("_pin_suggest", None)
                return self._handoff(ship, ctx, "pincode_unknown", key="handoff_pincode")
        if intent == "same_address" and not nlu.has_address:
            return self._offer_keep_address(ship, ctx)
        if intent == "dont_know":
            if ctx.asked in ("pincode", "pincode_suggest") or (s.get("line1") and not s.get("pincode")):
                pin = ship.pincode
                if pin and "pincode" not in (ship.courier_remark or "").lower() and ctx.asked != "pincode_suggest" \
                        and _same_area(" ".join(filter(None, [s.get("line1"), s.get("_city")])) or None, ship):
                    s["_pin_suggest"] = pin
                    ctx.asked = "pincode_suggest"
                    return [self._r(ctx, "pincode_suggest", ship, pin=pin)]
                return self._handoff(ship, ctx, "pincode_unknown", key="handoff_pincode")
            if ctx.asked in ("address", "line1") or (ctx.reason == "ADDRESS_ISSUE" and not s.get("_keep_address")):
                return self._offer_keep_address(ship, ctx)
            if ctx.asked in ("date_slot", "date", "slot", None):
                first = earliest_valid()
                if first is not None:
                    s.setdefault("date", first.isoformat())
                    ctx.asked = "slot"
                    return [self._r(ctx, "dont_know_date", ship, suggest=fmt_date(date.fromisoformat(s["date"]), ctx.lang))]
        # contextual yes/no to the opening question
        if intent in ("affirm", "want"):
            if ctx.asked == "cod" and intent == "affirm":
                intent = "prepaid"
            elif ctx.asked == "rto_or_redeliver" or ctx.reason == "CUSTOMER_REFUSED":
                ctx.asked = "date_slot"
                return [self._r(ctx, "ask_date_slot", ship)]
        if intent == "affirm" and ctx.asked == "pincode" and ctx.slots.get("_unserviceable"):
            # customer insists the unserviceable pincode is right: a human must check coverage
            return self._handoff(ship, ctx, "unserviceable_pincode_insisted")
        if intent == "deny":
            if ctx.reason == "CUSTOMER_REFUSED" and s.get("_rto_declined") and ctx.asked in ("date_slot", "date", "slot", None):
                # said no to returning it, now no to a delivery day: ask them to pick one, once
                if s.get("_choice_asked"):
                    return self._handoff(ship, ctx, "conflicting_answers")
                s["_choice_asked"] = True
                ctx.asked = "deliver_or_cancel"
                return [self._r(ctx, "deliver_or_cancel", ship)]
            if ctx.reason == "CUSTOMER_REFUSED" and ctx.asked in ("date_slot", None) and not ctx.slots:
                intent = "rto"
            elif ctx.asked == "cod":
                ctx.asked = "date_slot"
                return [self._r(ctx, "ask_date_slot", ship)]

        if intent == "prepaid":
            if "payment-mode" not in self.brand.allowed_actions:
                ctx.asked = "date_slot"
                return [self._r(ctx, "prepaid_unavailable", ship)]
            return await self._propose_prepaid(ship, ctx, nlu)
        if intent == "address" or (nlu.has_address and ctx.asked in ("address", "pincode", "line1")):
            return await self._address(ship, ctx, nlu)
        if intent == "reattempt" or nlu.has_date_or_slot:
            return await self._reattempt(ship, ctx, nlu)
        if intent == "rto":
            if "rto" not in self.brand.allowed_actions:
                return self._handoff(ship, ctx, "rto_not_allowed", key="action_unavailable")
            ctx.pending = [{"action": "rto", "payload": {"reason": _rto_reason(ship, nlu)}}]
            ctx.pending_kind, ctx.state, ctx.asked = "rto", "confirming", "confirm"
            return [self._r(ctx, "confirm_rto", ship)]
        if intent == "affirm" and ctx.asked not in ("confirm",):
            intent = "want"  # "ok", "yes I want it" to an open question: they're keen, just ask again plainly
        if intent == "want":
            if ctx.asked not in ("address", "pincode", "line1"):
                ctx.asked = "slot" if ctx.slots.get("date") and not ctx.slots.get("slot") else "date_slot"
            return [self._reask(ship, ctx)]  # keeps a day we already agreed on
        # off-topic / unknown: steer back, give up after 3 strikes
        ctx.strikes += 1
        if ctx.strikes >= MAX_STRIKES:
            return self._handoff(ship, ctx, "repeated_offtopic_or_unclear")
        key = "redirect_prefix" if (intent == "offtopic" or nlu.offtopic) else "not_understood_prefix"
        return [self._r(ctx, key, ship) + self._reask(ship, ctx)]

    async def _propose_prepaid(self, ship: Shipment, ctx: Ctx, nlu: NLUResult) -> list[str]:
        ctx.pending = [{"action": "payment-mode", "payload": {"mode": "prepaid"}}]
        ctx.pending_kind, ctx.state, ctx.asked = "prepaid", "confirming", "confirm"
        msg = self._r(ctx, "confirm_prepaid", ship)
        if nlu.has_date_or_slot:
            ok, extra = self._merge_date(ctx, nlu)
            if ok:
                ctx.pending.append({"action": "reattempt", "payload": self._reattempt_payload(ctx)})
                msg = msg + " " + self._r(ctx, "confirm_reattempt", ship, date=fmt_date(date.fromisoformat(ctx.slots["date"]), ctx.lang), slot=fmt_slot(ctx.slots["slot"], ctx.lang))
        return [msg]

    def _merge_date(self, ctx: Ctx, nlu: NLUResult) -> tuple[bool, str | None]:
        """Merge date/slot from this turn into ctx.slots. Returns (complete_and_valid, problem_key)."""
        s = ctx.slots
        if nlu.slot:
            s["slot"] = nlu.slot
        elif nlu.flexible_slot and not s.get("slot"):
            s["slot"] = "afternoon"
        problem = None
        if nlu.day_offset is not None or nlu.weekday is not None or nlu.out_of_range:
            res = dates_mod.resolve(dates_mod.DateSlot(offset=nlu.day_offset, weekday=nlu.weekday, out_of_range=nlu.out_of_range))
            if res.ok and res.date:
                s["date"] = res.date.isoformat()
            else:
                s.pop("date", None)
                problem = res.problem
                if res.suggestion:
                    s["_suggest"] = res.suggestion.isoformat()
        if problem:
            return False, problem
        if s.get("date") and s.get("slot"):
            left = open_slots(date.fromisoformat(s["date"]))
            if s["slot"] not in left:  # e.g. "today morning" asked at 11am: that run has already left
                s["_passed"] = s.pop("slot")
                s["_open"] = left
                return False, "slot_passed"
        return bool(s.get("date") and s.get("slot")), None

    def _reattempt_payload(self, ctx: Ctx) -> dict:
        note = "Rescheduled by customer via NDR chat"
        if ctx.outcome_detail.get("courier_disputed"):
            note += ". Customer says nobody came/called: please call before delivering"
        return {"date": ctx.slots["date"], "slot": ctx.slots["slot"], "note": note}

    async def _reattempt(self, ship: Shipment, ctx: Ctx, nlu: NLUResult) -> list[str]:
        if "reattempt" not in self.brand.allowed_actions:
            return self._handoff(ship, ctx, "reattempt_not_allowed", key="action_unavailable")
        ok, problem = self._merge_date(ctx, nlu)
        s = ctx.slots
        if problem == "today_closed":
            sug = s.pop("_suggest", None)
            if sug:  # pre-fill the earliest day; the customer only has to pick a time (or name another day)
                s["date"] = sug
                if s.get("slot"):  # they already gave a time: offer that time on the next day, as a yes/no
                    ctx.pending = [{"action": "reattempt", "payload": self._reattempt_payload(ctx)}]
                    ctx.pending_kind, ctx.state, ctx.asked = "reattempt", "confirming", "confirm"
                    return [self._r(ctx, "today_closed_confirm", ship, date=fmt_date(date.fromisoformat(sug), ctx.lang), slot=fmt_slot(s["slot"], ctx.lang))]
                ctx.asked = "slot"
                return [self._r(ctx, "today_closed", ship, suggest=fmt_date(date.fromisoformat(sug), ctx.lang))]
            ctx.asked = "date_slot"
            return [self._r(ctx, "out_of_range", ship)]
        if problem == "slot_passed":
            passed, left = s.pop("_passed", None), s.pop("_open", [])
            ctx.asked = "slot"
            return [self._r(ctx, "slot_passed", ship, slot=fmt_slot(passed, ctx.lang) if passed else "",
                            open=", ".join(fmt_slot(x, ctx.lang) for x in left))]
        if problem in ("sunday", "out_of_range", "past"):
            sug = s.pop("_suggest", None)
            ctx.asked = "date_slot"
            if problem == "sunday":
                return [self._r(ctx, "sunday", ship, suggest=fmt_date(date.fromisoformat(sug), ctx.lang) if sug else "")]
            return [self._r(ctx, problem, ship)]
        if not s.get("date"):
            ctx.asked = "date"
            return [self._r(ctx, "ask_date", ship)]
        if not s.get("slot"):
            ctx.asked = "slot"
            return [self._r(ctx, "ask_slot", ship, date=fmt_date(date.fromisoformat(s["date"]), ctx.lang))]
        actions = [a for a in ctx.pending if a["action"] in ("address", "payment-mode")] if ctx.pending_kind in ("address", "prepaid") else []
        ctx.pending = actions + [{"action": "reattempt", "payload": self._reattempt_payload(ctx)}]
        ctx.pending_kind = ctx.pending_kind if actions else "reattempt"
        ctx.state, ctx.asked = "confirming", "confirm"
        d, sl = fmt_date(date.fromisoformat(s["date"]), ctx.lang), fmt_slot(s["slot"], ctx.lang)
        if ctx.pending_kind == "address":
            return [self._confirm_address_text(ship, ctx) + " " + self._r(ctx, "confirm_reattempt", ship, date=d, slot=sl)]
        return [self._r(ctx, "confirm_reattempt", ship, date=d, slot=sl)]

    def _confirm_address_text(self, ship: Shipment, ctx: Ctx) -> str:
        s = ctx.slots
        return self._r(ctx, "confirm_address", ship, line1=s.get("line1"), lm=landmark_text(s.get("landmark"), ctx.lang), pincode=s.get("pincode"))

    async def _address(self, ship: Shipment, ctx: Ctx, nlu: NLUResult) -> list[str]:
        if "address" not in self.brand.allowed_actions:
            return self._handoff(ship, ctx, "address_not_allowed", key="action_unavailable")
        s = ctx.slots
        ctx.pending_kind = "address"
        if nlu.line1:
            s["line1"] = nlu.line1
        if nlu.city:
            s["_city"] = nlu.city
        if nlu.landmark:
            s["landmark"] = nlu.landmark
        if nlu.bad_pincode and not nlu.pincode:
            s.pop("pincode", None)
            ctx.asked = "pincode"
            await self._ev("pincode_rejected", pincode=nlu.bad_pincode, reason="not_6_digits")
            return [self._r(ctx, "bad_pincode", ship, pin=nlu.bad_pincode)]
        if nlu.pincode:
            try:
                pin = await self.tools.check_pincode(nlu.pincode)
            except Exception:  # noqa: BLE001 - TMS down: let the write-time check decide
                pin = {"valid": True, "serviceable": True, "unchecked": True}
            await self._ev("pincode_checked", pincode=nlu.pincode, result=pin)
            if not pin.get("valid", True):
                s.pop("pincode", None)
                ctx.asked = "pincode"
                return [self._r(ctx, "bad_pincode", ship, pin=nlu.pincode)]
            if not pin.get("serviceable", True):
                s.pop("pincode", None)
                s["_unserviceable"] = nlu.pincode
                ctx.asked = "pincode"
                return [self._r(ctx, "unserviceable", ship, pin=nlu.pincode)]
            s.pop("_unserviceable", None)
            s["pincode"] = nlu.pincode
        # sensible fallbacks to what the TMS already has
        remark = (ship.courier_remark or "").lower()
        if not s.get("line1") and (s.get("pincode") or s.get("landmark")) and "house number" not in remark and ship.line1:
            s["line1"] = ship.line1
            s["_line1_from_tms"] = True
        if not s.get("pincode") and s.get("landmark") and "pincode" not in remark and ship.pincode and s.get("_line1_from_tms") is not None:
            s["pincode"] = ship.pincode
        if not s.get("line1"):
            ctx.asked = "line1" if s.get("pincode") else "address"
            return [self._r(ctx, "ask_line1" if s.get("pincode") else "ask_address", ship)]
        if not s.get("pincode"):
            ctx.asked = "pincode"
            return [self._r(ctx, "ask_pincode", ship)]
        payload = {"line1": s["line1"], "landmark": s.get("landmark") or "", "city": ship.city or "", "pincode": s["pincode"]}
        ctx.pending = [{"action": "address", "payload": payload}]
        msg = self._confirm_address_text(ship, ctx)
        if nlu.has_date_or_slot:
            ok, _ = self._merge_date(ctx, nlu)
            if ok:
                ctx.pending.append({"action": "reattempt", "payload": self._reattempt_payload(ctx)})
                msg += " " + self._r(ctx, "confirm_reattempt", ship, date=fmt_date(date.fromisoformat(s["date"]), ctx.lang), slot=fmt_slot(s["slot"], ctx.lang))
        ctx.state, ctx.asked = "confirming", "confirm"
        return [msg]

    async def _after_resolved(self, ship: Shipment, ctx: Ctx, nlu: NLUResult) -> list[str]:
        if nlu.intent == "abuse":
            return [self._r(ctx, "abuse_close", ship)]
        if nlu.intent == "promise_ask":
            return [self._r(ctx, "no_promise", ship)]
        done = {w["action"]: w for w in ctx.writes if w.get("status") in ("succeeded", "verified_after_loss", "unknown")}
        if (nlu.has_date_or_slot or nlu.intent in ("reattempt", "rto")) and "reattempt" in done:
            # never double-book: changes after a confirmed reschedule go to a human
            p = done["reattempt"]["payload"]
            return self._handoff(ship, ctx, "changed_mind_after_reschedule", key="changed_mind",
                                 date=fmt_date(date.fromisoformat(p["date"]), ctx.lang), slot=fmt_slot(p["slot"], ctx.lang))
        if nlu.intent in ("reattempt", "address", "prepaid") and not done:
            ctx.state = "collecting"
            return await self._collecting(ship, ctx, nlu)
        if nlu.intent in ("reattempt", "address", "prepaid", "rto", "deny"):
            return self._handoff(ship, ctx, "change_after_resolution", key="handoff")
        return [self._r(ctx, "already_done", ship)]

    # ---------------------------------------------------------- actions
    async def _opt_out(self, ship: Shipment, ctx: Ctx) -> list[str]:
        already = ctx.state == "opted_out"
        ctx.state, ctx.outcome, ctx.pending, ctx.pending_kind = "opted_out", "opted_out", [], None
        if already:
            return []
        res = await self.tools.write("opt-out", {})
        ctx.writes.append({"action": "opt-out", "payload": {}, "status": res.status})
        await self._ev("opt_out", tms_status=res.status)
        return [self._r(ctx, "optout_done", ship)]

    def _handoff(self, ship: Shipment, ctx: Ctx, reason: str, key: str = "handoff", prefix: str = "", **kw) -> list[str]:
        ctx.state, ctx.needs_human, ctx.handoff_reason = "handoff", True, reason
        ctx.outcome = ctx.outcome or "handoff"
        ctx.outcome_detail["handoff_reason"] = reason
        msg = self._r(ctx, key, ship, **kw)
        return [(prefix + " " + msg).strip()]

    async def _execute(self, ship: Shipment, ctx: Ctx) -> list[str]:
        replies: list[str] = []
        done_actions: list[str] = []
        for item in list(ctx.pending):
            action, payload = item["action"], item["payload"]
            prev = next((w for w in ctx.writes if w["action"] == action and w["status"] in ("succeeded", "verified_after_loss", "unknown")), None)
            if prev and action == "reattempt" and prev["payload"] != payload:
                ctx.pending = []
                return self._handoff(ship, ctx, "second_reschedule_blocked", key="changed_mind",
                                     date=fmt_date(date.fromisoformat(prev["payload"]["date"]), ctx.lang), slot=fmt_slot(prev["payload"]["slot"], ctx.lang))
            if prev and prev["payload"] == payload:
                done_actions.append(action)
                continue
            res = await self.tools.write(action, payload)
            ctx.writes.append({"action": action, "payload": payload, "status": res.status, "error": res.error_code})
            if res.ok or res.status == "unknown":
                done_actions.append(action)
                if action == "payment-mode":
                    body = res.body if isinstance(res.body, dict) else {}
                    ctx.outcome_detail["payment_link"] = body.get("payment_link") or f"https://pay.dellivery.example/{ship.awb}"
                if res.status == "unknown":
                    ctx.outcome_detail["pending_reconcile"] = True
                continue
            # business failure
            ctx.pending = []
            code = res.error_code or ""
            if code == "OPTED_OUT":
                ctx.state, ctx.outcome = "opted_out", "opted_out"
                return []
            if code in ("BAD_DATE", "BAD_SLOT"):
                ctx.slots.pop("date", None)
                ctx.state, ctx.asked = "collecting", "date_slot"
                return [self._r(ctx, "out_of_range", ship)]
            if code in ("NOT_SERVICEABLE", "BAD_PINCODE", "INVALID_PINCODE"):
                pin = ctx.slots.pop("pincode", "")
                ctx.state, ctx.asked, ctx.pending_kind = "collecting", "pincode", "address"
                return [self._r(ctx, "unserviceable", ship, pin=pin)]
            return self._handoff(ship, ctx, f"write_failed:{code}", key="write_failed")

        ctx.pending = []
        ctx.state = "resolved"
        s = ctx.slots
        outcome_bits = []
        if "address" in done_actions:
            outcome_bits.append("address_updated")
            replies.append(self._r(ctx, "done_address", ship, line1=s.get("line1"), lm=landmark_text(s.get("landmark"), ctx.lang), pincode=s.get("pincode")))
        if "payment-mode" in done_actions:
            outcome_bits.append("prepaid")
            replies.append(self._r(ctx, "done_prepaid", ship, link=ctx.outcome_detail.get("payment_link", "")))
        if "reattempt" in done_actions:
            outcome_bits.append("reattempt_scheduled")
            replies.append(self._r(ctx, "done_reattempt", ship, date=fmt_date(date.fromisoformat(s["date"]), ctx.lang), slot=fmt_slot(s["slot"], ctx.lang)))
        if "rto" in done_actions:
            outcome_bits.append("rto_confirmed")
            replies.append(self._r(ctx, "done_rto", ship))
        ctx.outcome = "+".join(outcome_bits) or "resolved"
        ctx.outcome_detail.update({k: v for k, v in s.items() if not k.startswith("_")})
        await self._ev("resolved", outcome=ctx.outcome)
        if ctx.outcome_detail.get("pending_reconcile"):
            replies.append(self._r(ctx, "write_pending", ship))
        return [" ".join(replies)]


def _money(v: Any) -> str:
    try:
        f = float(v)
        return str(int(f)) if f.is_integer() else f"{f:.2f}"
    except (TypeError, ValueError):
        return ""


def _rto_reason(ship: Shipment, nlu: NLUResult) -> str:
    return "Customer confirmed return via NDR chat (not ordered / does not want)"


def earliest_valid() -> date | None:
    v = valid_reattempt_dates()
    return v[0] if v else None


_GENERIC = {"road", "street", "lane", "flat", "house", "near", "sector", "nagar", "colony", "main", "cross", "block", "phase", "floor",
            "tower", "apartment", "apartments", "society", "the", "and", "opp", "behind", "gali", "marg", "plot", "no", "number"}


def _area_words(text: str | None) -> set[str]:
    import re as _re

    return {w for w in _re.findall(r"[^\W\d_]{3,}", (text or "").lower()) if w not in _GENERIC}


_CANCEL_WORDS = ("2", "two", "cancel", "return", "wapas", "vapas", "nahi chahiye", "nhi chahiye", "nahi chaiye",
                 "dont want", "don't want", "not needed", "रद्द", "कैंसिल", "वापस", "नहीं चाहिए", "ரத்து", "திருப்பி", "வேண்டாம்")
_DELIVER_WORDS = ("1", "one", "ek", "deliver", "delivery", "bhej do", "bhejo", "chahiye", "chaiye", "le lunga", "le lungi", "want",
                  "need", "डिलीवर", "डिलीवरी", "भेज दो", "चाहिए", "டெலிவரி", "அனுப்புங்கள்", "வேண்டும்")


def _deliver_or_cancel(text: str, nlu: NLUResult) -> str | None:
    """Answer to the explicit "1 = deliver, 2 = cancel" question. Cancel words are checked first ("nahi chahiye")."""
    t = re.sub(r"[^\w\s']", " ", (text or "").lower(), flags=re.UNICODE)
    words = set(t.split())
    def hit(opts):
        return any((o in words) if (o.isdigit() or len(o) <= 3) else (o in t) for o in opts)
    if nlu.rto or hit(_CANCEL_WORDS):
        return "cancel"
    if nlu.want or nlu.has_date_or_slot or nlu.prepaid or hit(_DELIVER_WORDS):
        return "deliver"
    return None


def _same_area(new_line1: str | None, ship: Shipment) -> bool:
    """Only offer the pincode on file when the new address is clearly the same place (shares a street/area/city word).
    A wrong pincode means a second failed delivery, so when in doubt a person looks it up."""
    if not new_line1:
        return True  # they kept the old address lines
    return bool(_area_words(new_line1) & _area_words(" ".join(filter(None, [ship.line1, ship.landmark, ship.city]))))
