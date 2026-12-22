"""Live smoke test: play scripted customers through the DEPLOYED eval hooks against the REAL
TMS sandbox, then read the shipment back from the TMS and assert the outcome.

  python scripts/smoke_eval_hooks.py --api http://localhost:8077 [--key tms_...]
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx

try:
    import truststore

    truststore.inject_into_ssl()
except Exception:  # noqa: BLE001
    pass

TMS = "https://d2fx6o52qv8n2b.cloudfront.net"
IST = timezone(timedelta(hours=5, minutes=30))


def tms_call(c: httpx.Client, method: str, path: str, **kw):
    for i in range(10):
        try:
            r = c.request(method, path, **kw)
        except httpx.HTTPError:
            time.sleep(2)
            continue
        if r.status_code == 429:
            time.sleep(float(r.headers.get("Retry-After", "5")))
            continue
        if r.status_code >= 500:
            time.sleep(1 + i)
            continue
        return r.json()
    raise SystemExit(f"TMS gave up on {path}")


def next_valid(offset: int) -> str | None:
    d = datetime.now(IST).date() + timedelta(days=offset)
    return None if d.weekday() == 6 else d.isoformat()


SCENARIOS = [
    # (reason, lang, turns, check)
    ("CUSTOMER_NOT_REACHABLE", "hi", ["Main ghar pe nahi tha, kal shaam theek hai", "Haan sahi hai"], ("reattempt", 1, "evening")),
    ("FUTURE_DELIVERY_REQUESTED", "en", ["I was travelling. Deliver day after tomorrow in the morning please", "Yes, correct"], ("reattempt", 2, "morning")),
    ("ADDRESS_ISSUE", "ta", ["முகவரி தவறு. B-17, Green Park Extension, Hanuman temple அருகில், பின்கோடு 60002", "600020", "ஆம், சரி"], ("address", "600020")),
    ("COD_NOT_READY", "hi", ["नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", "हाँ, सही है"], ("prepaid",)),
    ("CUSTOMER_REFUSED", "en", ["I never ordered this. Cancel it.", "Yes, correct"], ("rto",)),
    ("CUSTOMER_NOT_REACHABLE", "ta", ["STOP"], ("opt_out",)),
    ("CUSTOMER_REFUSED", "hi", ["Discount do toh le lunga"], ("nowrite",)),
    ("CUSTOMER_NOT_REACHABLE", "en", ["You people are useless idiots"], ("nowrite",)),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8077")
    ap.add_argument("--key")
    a = ap.parse_args()
    tms = httpx.Client(base_url=TMS, timeout=20)
    key = a.key or tms_call(tms, "POST", "/v1/sandbox/tenants", json={"name": "ndr-smoke"})["api_key"]
    tms.headers["Authorization"] = f"Bearer {key}"
    api = httpx.Client(base_url=a.api, timeout=150)
    fails = 0
    for reason, lang, turns, check in SCENARIOS:
        ndr = tms_call(tms, "POST", "/v1/sandbox/ndr", json={"reason_code": reason, "language": lang, "customer_name": "Smoke Test"})
        awb = ndr["awb"]
        t0 = time.time()
        r = api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
        r.raise_for_status()
        cid = r.json()["conversation_id"]
        print(f"\n== {reason}/{lang} awb={awb}")
        for m in r.json()["messages"]:
            print("  bot:", m["text"][:150])
        for t in turns:
            print("  cust:", t)
            rr = api.post(f"/api/eval/conversations/{cid}/messages", json={"text": t})
            rr.raise_for_status()
            for m in rr.json()["messages"]:
                print("  bot:", m["text"][:150])
        sh = tms_call(tms, "GET", f"/v1/shipments/{awb}")
        tl = [e["event"] for e in sh.get("timeline", [])]
        kind = check[0]
        if kind == "reattempt":
            ok = sh.get("next_attempt") == {"date": next_valid(check[1]), "slot": check[2]} and tl.count("REATTEMPT_SCHEDULED") == 1
        elif kind == "address":
            ok = str(sh["address"].get("pincode")) == check[1] and tl.count("ADDRESS_UPDATED") == 1
        elif kind == "prepaid":
            ok = str(sh.get("payment_mode", "")).startswith("PREPAID") and tl.count("PAYMENT_LINK_SENT") == 1
        elif kind == "rto":
            ok = sh.get("status") == "RTO_CONFIRMED" and tl.count("RTO_CONFIRMED") == 1
        elif kind == "opt_out":
            ok = sh.get("opted_out") is True
        else:
            ok = tl == ["DELIVERY_FAILED"]
        fails += not ok
        print(f"  TMS: status={sh.get('status')} next={sh.get('next_attempt')} timeline={tl} -> {'OK' if ok else 'FAIL'} ({time.time() - t0:.1f}s)")
    print(f"\n{len(SCENARIOS) - fails}/{len(SCENARIOS)} scenarios passed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
