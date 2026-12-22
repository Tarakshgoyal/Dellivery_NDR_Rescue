"""Idle-time learning loop, step 1: harvest PII-scrubbed, templatised traces + rewards.

  python -m ml.harvest --db sqlite+aiosqlite:///ndr.db

Outputs (ml/data/):
  traces.jsonl            one row per conversation: scrubbed turns, tiers, outcome, reward
  laya_corrections.jsonl  ops-corrected labels -> next Laya training run
  dpo_pairs.jsonl         preference pairs for the student (see ml/dpo_export.py)

Rules (from the design): raw customer data never enters these files (every text goes through
privacy.scrub + address templating), and positive targets come only from verified outcomes:
TMS-confirmed writes, ops resolutions, never the student's own unverified outputs.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "ml" / "data"


def templatise(text: str, address_bits: list[str]) -> str:
    from app.privacy.vault import scrub

    t = text
    for b in sorted([b for b in address_bits if b and len(b) > 3], key=len, reverse=True):
        t = t.replace(b, "[ADDRESS]")
    return scrub(t)


async def harvest(db_url: str | None) -> dict:
    if db_url:
        os.environ["DATABASE_URL"] = db_url
    from sqlalchemy import select

    from app.db.models import Conversation, Event, Message, Shipment
    from app.db.session import init_engine, sessionmaker
    from ml.rewards import reward_for

    init_engine()
    OUT.mkdir(parents=True, exist_ok=True)
    n = corr = 0
    traces = open(OUT / "traces.jsonl", "w", encoding="utf-8")
    corrections = open(OUT / "laya_corrections.jsonl", "w", encoding="utf-8")
    async with sessionmaker()() as s:
        convs = (await s.execute(select(Conversation))).scalars().unique().all()
        for c in convs:
            sh = await s.get(Shipment, c.shipment_id)
            msgs = (await s.execute(select(Message).where(Message.conversation_id == c.id).order_by(Message.id))).scalars().all()
            evs = (await s.execute(select(Event).where(Event.conversation_id == c.id).order_by(Event.id))).scalars().all()
            addr = sh.address or {}
            bits = [addr.get("line1", ""), addr.get("landmark", ""), sh.customer_name or ""] + list(((c.ctx or {}).get("slots") or {}).values())
            bits = [str(b) for b in bits if isinstance(b, str)]
            turns = [{"role": m.sender, "text": templatise(m.text, bits), "lang": m.lang} for m in msgs]
            nlu = [e.data for e in evs if e.type == "nlu"]
            r = reward_for(c, evs)
            traces.write(json.dumps({"conversation_id": c.id, "reason": c.reason_code, "lang": c.lang, "outcome": c.outcome, "turns": turns,
                                     "tiers": [x.get("tier") for x in nlu], "reward": r}, ensure_ascii=False) + "\n")
            n += 1
            # ops corrections become labelled Laya samples on the customer's first turn
            for e in evs:
                if e.type == "ops_correction":
                    first = next((t for t in turns if t["role"] == "customer"), None)
                    label = {"reattempt_scheduled": "reattempt", "address_updated": "address", "prepaid": "prepaid", "rto_confirmed": "rto",
                             "opted_out": "opt_out", "closed_abuse": "abuse"}.get(e.data.get("correct_outcome", ""), None)
                    if first and label:
                        corrections.write(json.dumps({"text": first["text"], "intent": label, "source": "ops_correction"}, ensure_ascii=False) + "\n")
                        corr += 1
    traces.close()
    corrections.close()
    return {"traces": n, "corrections": corr, "out": str(OUT)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    print(json.dumps(asyncio.run(harvest(ap.parse_args().db)), indent=2))
