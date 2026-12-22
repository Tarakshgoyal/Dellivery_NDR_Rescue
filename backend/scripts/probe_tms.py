"""Probe the Dellivery TMS sandbox and record real responses as test fixtures.

Usage: python scripts/probe_tms.py [--key KEY]
Creates a tenant if no key is given (and prints it), then calls every endpoint once
(retrying 5xx / 429 politely) and writes tests/fixtures/tms_*.json.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx
import truststore

truststore.inject_into_ssl()

BASE = "https://d2fx6o52qv8n2b.cloudfront.net"
OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


def call(client: httpx.Client, method: str, path: str, **kw) -> tuple[int, dict, object]:
    for attempt in range(8):
        try:
            r = client.request(method, path, **kw)
        except httpx.HTTPError as e:
            print(f"  {method} {path}: transport error {e!r}, retrying")
            time.sleep(1.5 * (attempt + 1))
            continue
        if r.status_code == 429:
            wait = float(r.headers.get("Retry-After", "5"))
            print(f"  429, sleeping {wait}s")
            time.sleep(wait)
            continue
        if r.status_code >= 500:
            print(f"  {method} {path}: {r.status_code}, retrying")
            time.sleep(1.0 * (attempt + 1))
            continue
        try:
            body = r.json()
        except ValueError:
            body = r.text
        return r.status_code, dict(r.headers), body
    raise SystemExit(f"gave up on {method} {path}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    rec: dict[str, object] = {}
    with httpx.Client(base_url=BASE, timeout=20) as c:
        key = args.key
        if not key:
            st, _, body = call(c, "POST", "/v1/sandbox/tenants", json={"name": "ndr-rescue-probe"})
            rec["create_tenant"] = {"status": st, "body": body}
            print("tenant:", json.dumps(body))
            key = body.get("api_key") or body.get("key") or body.get("token")  # type: ignore[union-attr]
        c.headers["Authorization"] = f"Bearer {key}"

        def rc(name: str, method: str, path: str, **kw):
            st, hdr, body = call(c, method, path, **kw)
            rec[name] = {"status": st, "body": body,
                         "headers": {k: v for k, v in hdr.items() if k.lower().startswith(("x-", "retry", "idempot"))}}
            print(f"{name}: {st} {json.dumps(body, ensure_ascii=False)[:600]}")
            return body

        page = rc("ndr_page1", "GET", "/v1/ndr", params={"status": "open", "page": 1, "per_page": 3})
        items = page.get("items") or page.get("data") or page.get("ndrs") or []  # type: ignore[union-attr]
        by_reason: dict[str, dict] = {}
        p = 1
        while len(by_reason) < 5 and p < 6:
            pg = rc(f"ndr_page_scan{p}", "GET", "/v1/ndr", params={"status": "open", "page": p, "per_page": 50})
            for it in (pg.get("items") or pg.get("data") or pg.get("ndrs") or []):  # type: ignore[union-attr]
                by_reason.setdefault(it["reason_code"], it)
            p += 1
        rec["by_reason_sample"] = by_reason
        first = items[0] if items else next(iter(by_reason.values()))
        awb = first["awb"]
        rc("ndr_by_awb", "GET", "/v1/ndr", params={"awb": awb})
        rc("shipment", "GET", f"/v1/shipments/{awb}")
        rc("pincode_ok", "GET", f"/v1/pincodes/{first['address']['pincode']}")
        rc("pincode_5digit", "GET", "/v1/pincodes/41102")
        rc("pincode_unknown", "GET", "/v1/pincodes/999999")

        from datetime import datetime, timedelta, timezone
        ist = timezone(timedelta(hours=5, minutes=30))
        d = datetime.now(ist).date() + timedelta(days=1)
        if d.weekday() == 6:
            d += timedelta(days=1)
        body = {"date": d.isoformat(), "slot": "evening", "note": "probe"}
        rc("reattempt", "POST", f"/v1/shipments/{awb}/reattempt", json=body, headers={"Idempotency-Key": f"probe-{awb}-1"})
        rc("reattempt_replay_same_key", "POST", f"/v1/shipments/{awb}/reattempt", json=body, headers={"Idempotency-Key": f"probe-{awb}-1"})
        rc("reattempt_sunday", "POST", f"/v1/shipments/{awb}/reattempt",
           json={"date": (d + timedelta(days=(6 - d.weekday()) % 7)).isoformat(), "slot": "morning"},
           headers={"Idempotency-Key": f"probe-{awb}-sun"})
        rc("shipment_after_reattempt", "GET", f"/v1/shipments/{awb}")

        a2 = by_reason.get("ADDRESS_ISSUE", first)["awb"]
        rc("address_bad_pin", "POST", f"/v1/shipments/{a2}/address",
           json={"line1": "Flat 1", "landmark": "x", "city": "Pune", "pincode": "999999"}, headers={"Idempotency-Key": f"probe-{a2}-badpin"})
        rc("address", "POST", f"/v1/shipments/{a2}/address",
           json={"line1": "Flat 302, Shanti Apartments", "landmark": "SBI ATM", "city": by_reason.get("ADDRESS_ISSUE", first)["address"]["city"],
                 "pincode": by_reason.get("ADDRESS_ISSUE", first)["address"]["pincode"]}, headers={"Idempotency-Key": f"probe-{a2}-addr"})
        rc("shipment_after_address", "GET", f"/v1/shipments/{a2}")

        a3 = by_reason.get("COD_NOT_READY", first)["awb"]
        rc("payment_mode", "POST", f"/v1/shipments/{a3}/payment-mode", json={"mode": "prepaid"}, headers={"Idempotency-Key": f"probe-{a3}-pp"})
        rc("shipment_after_payment", "GET", f"/v1/shipments/{a3}")
        a4 = by_reason.get("CUSTOMER_REFUSED", first)["awb"]
        rc("rto", "POST", f"/v1/shipments/{a4}/rto", json={"reason": "customer says not ordered"}, headers={"Idempotency-Key": f"probe-{a4}-rto"})
        rc("shipment_after_rto", "GET", f"/v1/shipments/{a4}")
        a5 = by_reason.get("CUSTOMER_NOT_REACHABLE", first)["awb"]
        rc("opt_out", "POST", f"/v1/shipments/{a5}/opt-out", json={}, headers={"Idempotency-Key": f"probe-{a5}-oo"})
        rc("shipment_after_opt_out", "GET", f"/v1/shipments/{a5}")
        rc("reattempt_after_opt_out", "POST", f"/v1/shipments/{a5}/reattempt", json=body, headers={"Idempotency-Key": f"probe-{a5}-ra"})
        rc("sandbox_ndr", "POST", "/v1/sandbox/ndr", json={"reason_code": "ADDRESS_ISSUE", "language": "ta", "customer_name": "Test User"})
        rc("closed_page", "GET", "/v1/ndr", params={"status": "closed", "page": 1, "per_page": 5})
        rc("unauth_check_404", "GET", "/v1/shipments/NOPE123")
    text = json.dumps(rec, indent=2, ensure_ascii=False).replace(key, "tms_REDACTED")  # fixtures are committed: never store the key
    (OUT / "tms_probe.json").write_text(text, encoding="utf-8")
    print("saved", OUT / "tms_probe.json", "key:", key, file=sys.stderr)


if __name__ == "__main__":
    main()
