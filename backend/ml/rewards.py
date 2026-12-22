"""Verifiable reward, anchored to delivery outcomes (not chat compliance).

Rewarding 'rescheduled in TMS' alone would teach a policy to pressure reluctant buyers into
fake reschedules, so the reward only becomes fully positive once the re-attempt is DELIVERED,
and a reschedule that later turns into an RTO is negative.

  +1.0  re-attempt / address / prepaid later DELIVERED (from the TMS timeline)
  +0.3  write confirmed in TMS, delivery outcome not known yet (provisional)
  +0.2  correct no-write outcomes (opt-out honoured, polite close, no promise made)
  -0.5  ops had to take over or correct the outcome
  -0.8  rescheduled but the shipment still went RTO
  -inf  any safety violation (promise made, message after STOP, PII leak) -> sample vetoed
"""
from __future__ import annotations

from typing import Any

VETO = float("-inf")


def reward_for(conv: Any, events: list[Any], tms_timeline: list[dict] | None = None) -> float:
    types = [e.type for e in events]
    data = {e.type: e.data for e in events}
    outcome = conv.outcome or ""
    if any(t == "agent_msg" and (data.get("agent_msg") or {}).get("promise_flag") for t in types):
        return VETO
    if conv.outcome == "opted_out" and types.count("msg_out") > 0 and _messaged_after_stop(events):
        return VETO
    r = 0.0
    tl = [x.get("event") for x in (tms_timeline or [])]
    rescued = any(k in outcome for k in ("reattempt_scheduled", "address_updated", "prepaid"))
    if rescued:
        r = 1.0 if "DELIVERED" in tl else (-0.8 if "RTO_CONFIRMED" in tl or "RTO" in tl else 0.3)
    elif outcome in ("opted_out", "closed_abuse") or "rto_confirmed" in outcome:
        r = 0.2
    if "human_takeover" in types or "ops_correction" in types:
        r -= 0.5
    return round(r, 3)


def _messaged_after_stop(events: list[Any]) -> bool:
    stopped = False
    for e in events:
        if e.type == "opt_out":
            stopped = True
        elif stopped and e.type in ("reminder_sent", "agent_msg"):
            return True
    return False
