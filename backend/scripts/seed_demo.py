"""Seed a deployment with realistic demo conversations, through its public API.

Nothing is inserted directly: each conversation is a fresh NDR created in the TMS sandbox
(POST /api/ops/simulate), then played as the customer through the web-chat endpoint, so the
agent, the confirm step and the idempotent TMS write-backs all run for real. Customer turns
come from the pilot set in data/sample_conversations.jsonl (all resolved correctly by the eval).

  python scripts/seed_demo.py --api https://<render-app>.onrender.com
  python scripts/seed_demo.py --api http://localhost:8077 --token <OPS_TOKEN>

Signs in as reviewer when no token is given (needs REVIEWER_ACCESS=true on the server).
Needs EVAL_HOOKS_ENABLED=true for the no-reply scenarios (they fast-forward the reminder timer).
Run it in the daytime: during quiet hours (21:00-09:00 IST) new chats are held.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

import httpx

try:  # corporate/antivirus TLS interception on dev machines
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[2]
NAMES = ["Priya Sharma", "Rahul Verma", "Ananya Iyer", "Arjun Mehta", "Kavya Nair", "Rohan Gupta", "Sneha Reddy", "Vikram Singh",
         "Meera Pillai", "Aditya Joshi", "Pooja Patel", "Karthik Raman", "Neha Kapoor", "Siddharth Rao", "Divya Menon", "Amit Kumar",
         "Lakshmi Subramanian", "Farhan Sheikh", "Isha Malhotra", "Manoj Tiwari", "Revathi Krishnan", "Saurabh Jain", "Nandini Das",
         "Harish Chandra", "Tanvi Desai", "Gaurav Saxena"]
# gold action -> how many to seed. Every language is covered across the set.
MIX = {"reattempt": 6, "address_update": 4, "prepaid": 3, "rto": 2, "opt_out": 2, "close_politely": 2, "no_promise": 2, "redirect": 1}
WEEKDAY = re.compile(r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|somvar|mangal|budh|guru|shukra|shani|ravivar|"
                     r"सोमवार|मंगलवार|बुधवार|गुरुवार|शुक्रवार|शनिवार|रविवार|திங்கள்|செவ்வாய்|புதன்|வியாழன்|வெள்ளி|சனி|ஞாயிறு", re.I)
SANDBOX_LANG = {"en": "en", "hi": "hi", "hinglish": "hi", "ta": "ta"}


def pick(rows: list[dict], rng: random.Random) -> list[tuple[str, dict]]:
    """[(scenario, row)]: resolved chats per MIX, plus no-reply and mid-conversation ones."""
    out: list[tuple[str, dict]] = []
    for action, n in MIX.items():
        # weekday names are relative to the pilot's frozen Monday, so they could land outside the booking window today
        pool = [r for r in rows if r["gold"]["action"] == action and not any(WEEKDAY.search(t) for t in r["customer_turns"])]
        langs = ["en", "hinglish", "hi", "ta"]
        rng.shuffle(langs)
        for i in range(n):
            cands = [r for r in pool if r["language"] == langs[i % 4]] or pool
            r = rng.choice(cands)
            pool.remove(r)
            out.append(("resolve", r))
    noreply = [r for r in rows if r["gold"]["action"] == "no_reply"]
    out += [("no_reply_handoff", rng.choice(noreply)), ("no_reply_handoff", rng.choice(noreply)), ("reminder_only", rng.choice(noreply))]
    open_ = [r for r in rows if r["gold"]["action"] in ("reattempt", "prepaid") and len(r["customer_turns"]) >= 2
             and not any(WEEKDAY.search(t) for t in r["customer_turns"])]
    out += [("awaiting_confirm", rng.choice(open_)), ("awaiting_confirm", rng.choice(open_)), ("untouched", rng.choice(noreply))]
    return out


class Api:
    def __init__(self, base: str, token: str | None):
        self.c = httpx.Client(base_url=base.rstrip("/"), timeout=120)
        if not token:
            r = self.c.post("/api/auth/reviewer")
            if r.status_code != 200:
                sys.exit(f"reviewer sign-in failed ({r.status_code}); pass --token <OPS_TOKEN>")
            token = r.json()["token"]
        self.c.headers["X-Ops-Token"] = token

    def post(self, path: str, body: dict | None = None) -> dict:
        for attempt in range(4):
            r = self.c.post(path, json=body or {})
            if r.status_code == 429 or r.status_code >= 502:
                time.sleep(min(30, float(r.headers.get("Retry-After") or 5 * (attempt + 1))))
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()
        return {}

    def get(self, path: str) -> dict:
        r = self.c.get(path)
        r.raise_for_status()
        return r.json()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", required=True, help="API base URL, e.g. https://dellivery-ndr-api.onrender.com")
    ap.add_argument("--token", default="", help="OPS_TOKEN (default: sign in as reviewer)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--limit", type=int, default=0, help="seed only the first N scenarios")
    args = ap.parse_args()

    rows = [json.loads(line) for line in (ROOT / "data" / "sample_conversations.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    rng = random.Random(args.seed)
    plan = pick(rows, rng)
    rng.shuffle(plan)
    if args.limit:
        plan = plan[: args.limit]
    api = Api(args.api, args.token or None)
    if not api.get("/healthz").get("ok"):
        sys.exit("API not healthy")
    names = NAMES[:]
    rng.shuffle(names)

    print(f"seeding {len(plan)} conversations into {args.api}")
    for i, (scenario, row) in enumerate(plan, 1):
        sim = api.post("/api/ops/simulate", {"reason_code": row["reason_code"], "language": SANDBOX_LANG[row["language"]],
                                              "customer_name": names[(i - 1) % len(names)]})
        cid, tok = sim["conversation_id"], sim["chat_token"]
        turns = row["customer_turns"]
        if scenario == "resolve":
            for t in turns:
                api.post(f"/api/chat/{tok}/messages", {"text": t})
        elif scenario == "awaiting_confirm":
            api.post(f"/api/chat/{tok}/messages", {"text": turns[0]})
        elif scenario == "no_reply_handoff":
            api.post(f"/api/eval/conversations/{cid}/advance")
            api.post(f"/api/eval/conversations/{cid}/advance")
        elif scenario == "reminder_only":
            api.post(f"/api/eval/conversations/{cid}/advance")
        c = api.get(f"/api/ops/conversations/{cid}")["conversation"]
        print(f"{i:>2}. {sim['awb']}  {row['reason_code']:<26} {row['language']:<9} {scenario:<17} -> "
              f"{c['status']}{' / ' + c['outcome'] if c.get('outcome') else ''}  (pilot {row['conversation_id']}: {row['gold']['action']})")
        time.sleep(2)  # stay well inside the TMS sandbox rate limit (30/min per key)


if __name__ == "__main__":
    main()
