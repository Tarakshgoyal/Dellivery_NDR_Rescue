from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import select

from ..config import get_settings
from ..db.models import Conversation, Shipment
from ..db.session import sessionmaker
from .auth import require_ops

router = APIRouter(prefix="/api/ops", tags=["metrics"], dependencies=[Depends(require_ops)])
RESCUE = ("reattempt_scheduled", "address_updated", "prepaid")
TARGETS = {"rto_rate_pct": 24.0, "reattempt_success_pct": 70.0, "median_ttr_min": 120.0, "contact_within_30m_pct": 100.0}


def _aware(d: datetime | None) -> datetime | None:
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _pct(a: int, b: int) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def _q(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    vals = sorted(vals)
    return round(vals[min(len(vals) - 1, int(q * len(vals)))], 1)


def is_rescued(outcome: str | None) -> bool:
    return bool(outcome) and any(r in outcome for r in RESCUE)


@router.get("/metrics")
async def metrics(source: str | None = None, brand: str | None = None):
    st = get_settings()
    async with sessionmaker()() as s:
        q = select(Conversation)
        if source:
            q = q.where(Conversation.source == source)
        if brand:
            q = q.where(Conversation.brand == brand)
        convs = (await s.execute(q)).scalars().unique().all()
        total_ndr = len((await s.execute(select(Shipment.id))).all())

    contacted = [c for c in convs if c.last_outbound_at is not None]
    replied = [c for c in contacted if c.first_customer_at]
    rescued = [c for c in contacted if is_rescued(c.outcome)]
    rto = [c for c in contacted if c.outcome and "rto_confirmed" in c.outcome]
    resolved = [c for c in contacted if c.status in ("resolved", "opted_out", "closed_abuse") or c.resolved_at]
    optouts = [c for c in convs if c.outcome == "opted_out"]
    handoffs = [c for c in contacted if c.needs_human]
    takeovers = [c for c in convs if c.taken_over_by]
    no_reply = [c for c in contacted if c.outcome == "handoff_no_reply"]
    reminders = [c for c in contacted if c.reminder_at]
    # after the rescue: what the TMS says happened next (filled by the status-sync worker)
    def tms(c):
        return ((c.shipment.tms_status if c.shipment else "") or "").upper()
    delivered = [c for c in rescued if tms(c) == "DELIVERED"]
    rto_after = [c for c in rescued if tms(c).startswith("RTO")]
    drifted = [c for c in convs if (c.ctx or {}).get("drift")]

    ttr = [(_aware(c.resolved_at) - _aware(c.created_at)).total_seconds() / 60 for c in resolved if c.resolved_at and c.created_at]
    ttfc: list[float] = []
    for c in contacted:
        att = (c.shipment.attempted_at if c.shipment else None)
        if att:
            try:
                a = datetime.fromisoformat(att.replace("Z", "+00:00"))
                ttfc.append(max(0.0, (_aware(c.created_at) - a).total_seconds() / 60))
            except ValueError:
                pass
    llm_cost = sum(c.llm_cost_inr or 0 for c in convs)
    channel_cost = len(contacted) * st.channel_inr_per_conversation
    total_cost = llm_cost + channel_cost

    def breakdown(key) -> list[dict]:
        groups: dict[str, list[Conversation]] = defaultdict(list)
        for c in contacted:
            groups[key(c) or "unknown"].append(c)
        rows = []
        for k, cs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            r = sum(1 for c in cs if is_rescued(c.outcome))
            rows.append({"key": k, "contacted": len(cs), "replied": sum(1 for c in cs if c.first_customer_at), "rescued": r,
                         "rescued_pct": _pct(r, len(cs)), "rto": sum(1 for c in cs if c.outcome and "rto_confirmed" in c.outcome),
                         "handoff": sum(1 for c in cs if c.needs_human)})
        return rows

    outcomes: dict[str, int] = defaultdict(int)
    for c in contacted:
        outcomes[c.outcome or ("awaiting_reply" if not c.first_customer_at else "in_progress")] += 1

    return {
        "totals": {
            "ndr_events": total_ndr, "conversations": len(convs), "contacted": len(contacted), "replied": len(replied),
            "reply_rate_pct": _pct(len(replied), len(contacted)), "resolved": len(resolved), "rescued": len(rescued),
            "rescued_pct": _pct(len(rescued), len(contacted)), "rescued_of_replied_pct": _pct(len(rescued), len(replied)),
            "rto_confirmed": len(rto), "opt_outs": len(optouts), "handoffs": len(handoffs), "takeovers": len(takeovers),
            "no_reply": len(no_reply), "reminders_sent": len(reminders),
            "delivered_after_rescue": len(delivered), "rto_after_rescue": len(rto_after), "tms_drift": len(drifted),
            "reattempt_success_pct": _pct(len(delivered), len(delivered) + len(rto_after)) if (delivered or rto_after) else None,
        },
        "time": {"median_ttr_min": _q(ttr, 0.5), "p90_ttr_min": _q(ttr, 0.9), "median_first_contact_min": _q(ttfc, 0.5),
                 "mean_ttr_min": round(statistics.mean(ttr), 1) if ttr else None},
        "cost": {"llm_inr": round(llm_cost, 3), "channel_inr": round(channel_cost, 2), "total_inr": round(total_cost, 2),
                 "per_rescued_inr": round(total_cost / len(rescued), 2) if rescued else None,
                 "per_conversation_inr": round(total_cost / len(contacted), 3) if contacted else None,
                 "rto_cost_avoided_inr": len(rescued) * 175, "finance_bar_inr": 10},
        "funnel": [
            {"stage": "NDR events", "n": total_ndr}, {"stage": "Contacted", "n": len(contacted)}, {"stage": "Replied", "n": len(replied)},
            {"stage": "Resolved", "n": len(resolved)}, {"stage": "Rescued", "n": len(rescued)},
        ],
        "outcomes": dict(outcomes),
        "by_reason": breakdown(lambda c: c.reason_code),
        "by_language": breakdown(lambda c: c.lang),
        "by_brand": breakdown(lambda c: c.brand),
        "targets": TARGETS,
    }
