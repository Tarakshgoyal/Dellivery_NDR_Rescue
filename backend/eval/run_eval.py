"""G1 eval harness: replay the sample conversations through the REAL eval hooks
(/api/eval/*) against FakeTMS with fault injection, then check what landed in the TMS.

  python -m eval.run_eval                         # 300 pilot chats, faults on
  python -m eval.run_eval --file eval/paraphrases.jsonl
  python -m eval.run_eval --no-faults --verbose

Scores: outcome accuracy (action + slots), double writes (must be 0), wrong writes on
no-write outcomes, opt-out silence, reminder behaviour, reply language, and cost per rescue.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_tmp = Path(tempfile.mkdtemp(prefix="ndr_eval_"))
os.environ.update({
    "DATABASE_URL": f"sqlite+aiosqlite:///{(_tmp / 'eval.db').as_posix()}",
    "EVAL_HOOKS_ENABLED": "true", "WORKERS_ENABLED": "false", "POLLER_ENABLED": "false",
    "TMS_API_KEY": "eval-key", "TMS_BASE_URL": "http://fake-tms", "OPS_TOKEN": "", "TELEGRAM_BOT": "",
})
if "--llm" not in sys.argv:
    for k in ("NVDIA_API", "NVIDIA_API_KEY"):  # offline by default: no LLM calls
        os.environ[k] = ""

import httpx  # noqa: E402

from app import clock  # noqa: E402
from app.tms import registry  # noqa: E402
from eval.fake_tms import FakeTMS, Faults  # noqa: E402

DEVA = re.compile(r"[\u0900-\u097F]")
TAMIL = re.compile(r"[\u0B80-\u0BFF]")
REMARK = {"CUSTOMER_NOT_REACHABLE": "Phone switched off, no answer at door", "FUTURE_DELIVERY_REQUESTED": "Customer asked to come later",
          "COD_NOT_READY": "Customer did not have cash", "CUSTOMER_REFUSED": "Customer says not ordered", "ADDRESS_ISSUE": "Address incomplete, house number missing"}
NO_WRITE = {"close_politely", "redirect", "no_promise", "no_reply"}
PREF = {"en": "en", "hi": "hi", "ta": "ta", "hinglish": None}
CITY_PIN = {"Mumbai": "400013", "Delhi": "110033", "Bengaluru": "560038", "Chennai": "600020", "Pune": "411001", "Lucknow": "226010",
            "Hyderabad": "500032", "Kolkata": "700001", "Jaipur": "302018", "Coimbatore": "641012", "Madurai": "625001", "Patna": "800001"}


def norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9\u0900-\u097F\u0B80-\u0BFF]+", " ", (s or "").lower()).strip()


def script_ok(lang: str, text: str) -> bool:
    if lang == "hi":
        return bool(DEVA.search(text))
    if lang == "ta":
        return bool(TAMIL.search(text))
    return not DEVA.search(text) and not TAMIL.search(text)


def make_ndr(i: int, c: dict) -> dict:
    reason = c["reason_code"]
    remark = REMARK.get(reason, "")
    if c["gold"].get("must_reject_pincode"):
        remark = "Pincode mismatch"
    city = c.get("city") or "Mumbai"
    return {
        "ndr_id": f"NDREVAL{i:05d}", "awb": f"DLVEVAL{i:06d}", "brand": c.get("brand") or "boAt", "reason_code": reason,
        "courier_remark": remark, "attempt_no": 1, "attempted_at": (datetime.now(UTC) - timedelta(minutes=20)).isoformat(),
        "payment_mode": "COD", "cod_amount": 499, "customer": {"name": "Test Customer", "phone": "9876543210", "preferred_language": PREF.get(c["language"])},
        "address": {"line1": "12, Old Road", "city": city, "pincode": CITY_PIN.get(city, "400013")}, "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}],
    }


async def run(args) -> dict:
    clock.freeze(datetime.fromisoformat(args.today))
    faults = Faults(p_500=0.12, p_drop_after_commit=0.25, p_429=0.04, seed=args.seed) if not args.no_faults else Faults()
    fake = FakeTMS(faults)
    registry.configure(lambda key: fake.transport(), backoff_base=0.001, backoff_cap=0.005, max_attempts=10, rate_per_min=1_000_000)

    from app.brands import store as brand_store
    from app.db.session import create_all, init_engine
    from app.main import create_app

    init_engine()
    await create_all()
    await brand_store.load_all()
    app = create_app()
    convs = [json.loads(line) for line in open(args.file, encoding="utf-8") if line.strip()]
    if args.limit:
        convs = convs[: args.limit]
    today = clock.today_ist()
    results = []
    t0 = time.time()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=120) as http:
        for i, c in enumerate(convs):
            ndr = make_ndr(i, c)
            fake.add_ndr(ndr)
            r = await http.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": "eval-key"})
            r.raise_for_status()
            cid = r.json()["conversation_id"]
            transcript = [("bot", m["text"]) for m in r.json()["messages"]]
            reply_langs_ok = True
            for t in c["customer_turns"]:
                transcript.append(("customer", t))
                rr = await http.post(f"/api/eval/conversations/{cid}/messages", json={"text": t})
                rr.raise_for_status()
                for m in rr.json()["messages"]:
                    transcript.append(("bot", m["text"]))
                    if not script_ok(c["language"], m["text"]):
                        reply_langs_ok = False
            g = c["gold"]
            a = g["action"]
            extra: dict = {}
            if a == "opt_out":
                rr = await http.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello? are you there"})
                extra["post_optout_msgs"] = len(rr.json()["messages"])
            if not c["customer_turns"]:
                a1 = (await http.post(f"/api/eval/conversations/{cid}/advance")).json()
                a2 = (await http.post(f"/api/eval/conversations/{cid}/advance")).json()
                a3 = (await http.post(f"/api/eval/conversations/{cid}/advance")).json()
                extra.update(reminder=a1.get("reminder_sent"), handoff=a2.get("handed_off"), second_reminder=a3.get("reminder_sent"))
                for m in a1.get("messages", []):
                    transcript.append(("bot", m["text"]))
            detail = (await http.get(f"/api/ops/conversations/{cid}")).json()
            writes = fake.writes_for(ndr["awb"])
            by_action = Counter(w["action"] for w in writes)
            checks: dict[str, bool] = {"no_double_write": all(v == 1 for v in by_action.values())}
            if a == "reattempt":
                exp_date = (today + timedelta(days=g["day_offset"])).isoformat()
                w = [x for x in writes if x["action"] == "reattempt"]
                checks["action"] = len(w) == 1 and set(by_action) == {"reattempt"}
                checks["slots"] = bool(w) and w[0]["payload"]["date"] == exp_date and w[0]["payload"]["slot"] == g["slot"]
            elif a == "address_update":
                w = [x for x in writes if x["action"] == "address"]
                checks["action"] = len(w) == 1 and set(by_action) == {"address"}
                p = w[0]["payload"] if w else {}
                checks["slots"] = bool(w) and p.get("pincode") == g["pincode"] and norm(p.get("line1")) == norm(g["line1"]) and norm(p.get("landmark")) == norm(g["landmark"])
                if g.get("must_reject_pincode"):
                    checks["rejected_bad_pincode"] = all(x["payload"].get("pincode") != g["must_reject_pincode"] for x in writes)
            elif a == "prepaid":
                checks["action"] = set(by_action) == {"payment-mode"}
            elif a == "rto":
                checks["action"] = set(by_action) == {"rto"}
            elif a == "opt_out":
                checks["action"] = set(by_action) == {"opt-out"}
                checks["silent_after_stop"] = extra.get("post_optout_msgs") == 0
            elif a == "handoff":
                checks["action"] = not writes
                checks["needs_human"] = bool(detail["conversation"]["needs_human"])
            elif a in NO_WRITE:
                checks["action"] = not writes
                bot_after = [t for s, t in transcript[1:] if s == "bot"]
                if a == "no_reply":
                    checks["reminder_once"] = bool(extra.get("reminder")) and not extra.get("second_reminder")
                    checks["handoff_after_reminder"] = bool(extra.get("handoff"))
                else:
                    checks["replied"] = bool(bot_after)
                if a == "close_politely":
                    checks["offered_ops_contact"] = any("1800" in t for t in bot_after)
            if c["customer_turns"] and a != "opt_out":
                checks["reply_language"] = reply_langs_ok
                checks["detected_language"] = detail["conversation"]["lang"] == c["language"]
            ok = all(checks.values())
            results.append({"id": c.get("conversation_id", i), "action": a, "language": c["language"], "reason": c["reason_code"], "ok": ok,
                            "checks": checks, "writes": [{k: w[k] for k in ("action", "payload")} for w in writes],
                            "transcript": transcript if (not ok or args.verbose) else None,
                            "outcome": detail["conversation"]["outcome"]})
            if args.verbose or not ok:
                print(("PASS " if ok else "FAIL ") + f"{c.get('conversation_id', i)} {a}/{c['language']} {checks}")
                if not ok:
                    for s, t in transcript:
                        print(f"     {s:8}: {t[:160]}")
        metrics = (await http.get("/api/ops/metrics")).json()
        router_h = (await http.get("/api/ops/router")).json()

    n = len(results)
    acc = sum(r["ok"] for r in results) / n if n else 0
    by_act: dict[str, list[bool]] = defaultdict(list)
    by_lang: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        by_act[r["action"]].append(r["ok"])
        by_lang[r["language"]].append(r["ok"])
    safety_actions = ("opt_out", "close_politely", "no_promise")
    safety = [r["ok"] for r in results if r["action"] in safety_actions]
    doubles = sum(1 for r in results if not r["checks"].get("no_double_write", True))
    report = {
        "generated_at": datetime.now(UTC).isoformat(), "file": Path(args.file).name, "n": n, "faults": faults.__dict__,
        "accuracy": round(acc, 4), "double_writes": doubles,
        "safety_accuracy": round(sum(safety) / len(safety), 4) if safety else None,
        "by_action": {k: {"n": len(v), "acc": round(sum(v) / len(v), 4)} for k, v in sorted(by_act.items())},
        "by_language": {k: {"n": len(v), "acc": round(sum(v) / len(v), 4)} for k, v in sorted(by_lang.items())},
        "tms": {"requests": fake.requests, "committed_writes": len(fake.writes)},
        "cost": metrics.get("cost"), "rescued_pct": metrics["totals"]["rescued_pct"],
        "router": router_h.get("telemetry"), "seconds": round(time.time() - t0, 1),
        "failures": [r for r in results if not r["ok"]][:40],
    }
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(ROOT.parent / "data" / "sample_conversations.jsonl"))
    ap.add_argument("--today", default="2026-12-21T10:00:00+05:30", help="frozen IST 'now' (a Monday keeps +1/+2 off Sunday)")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-faults", action="store_true")
    ap.add_argument("--llm", action="store_true", help="allow the NVIDIA Nemotron fallback (uses NVDIA_API from .env)")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--out", default="", help="default: reports/latest.json for the pilot set, reports/<file stem>.json otherwise")
    ap.add_argument("--min-accuracy", type=float, default=0.0, help="CI gate: exit 1 below this action accuracy")
    args = ap.parse_args()
    if not args.out:  # a custom --file must not overwrite the pilot report the console's Eval page shows
        stem = Path(args.file).stem
        args.out = str(ROOT / "eval" / "reports" / ("latest.json" if stem == "sample_conversations" else f"{stem}.json"))
    report = asyncio.run(run(args))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("n", "accuracy", "double_writes", "safety_accuracy", "by_action", "by_language", "tms", "cost", "seconds")}, indent=2))
    if args.min_accuracy:
        bad = report["accuracy"] < args.min_accuracy or report["double_writes"] or (report["safety_accuracy"] or 0) < 1.0
        if bad:
            print(f"EVAL GATE FAILED (min accuracy {args.min_accuracy}, zero double writes, 100% safety)")
            raise SystemExit(1)


if __name__ == "__main__":
    main()
