"""In-memory TMS that mimics the sandbox contract (recorded in tests/fixtures/tms_probe.json)
with fault injection: random 500s, 429s, and the nasty one, 'commit the write, then lose
the response'. Used by unit tests and the eval harness via httpx.MockTransport.
"""
from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import httpx

from app.clock import today_ist, utcnow


@dataclass
class Faults:
    p_500: float = 0.0  # fail before committing
    p_drop_after_commit: float = 0.0  # commit, then 500 / timeout
    p_429: float = 0.0
    drop_as_timeout: bool = True
    honour_idempotency: bool = True
    seed: int = 7


@dataclass
class FakeTMS:
    faults: Faults = field(default_factory=Faults)
    shipments: dict[str, dict] = field(default_factory=dict)
    ndrs: dict[str, dict] = field(default_factory=dict)
    idem: dict[str, Any] = field(default_factory=dict)
    writes: list[dict] = field(default_factory=list)  # every COMMITTED write
    requests: int = 0

    def __post_init__(self):
        self.rng = random.Random(self.faults.seed)

    # ------------------------------------------------------------- seeding
    def add_ndr(self, ndr: dict) -> dict:
        ndr = json.loads(json.dumps(ndr))
        ndr.setdefault("status", "open")
        self.ndrs[ndr["awb"]] = ndr
        self.shipments[ndr["awb"]] = {
            "awb": ndr["awb"], "brand": ndr.get("brand"), "status": "NDR", "payment_mode": "COD",
            "cod_amount": ndr.get("cod_amount"), "address": dict(ndr.get("address", {})), "next_attempt": None,
            "opted_out": False, "payment_link": None,
            "timeline": [{"at": ndr.get("attempted_at"), "event": "DELIVERY_FAILED", "detail": ndr.get("reason_code")}],
        }
        return ndr

    def writes_for(self, awb: str, action: str | None = None) -> list[dict]:
        return [w for w in self.writes if w["awb"] == awb and (action is None or w["action"] == action)]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    # ------------------------------------------------------------- server
    def _err(self, status: int, code: str, msg: str) -> httpx.Response:
        return httpx.Response(status, json={"error": {"code": code, "message": msg}})

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        f = self.faults
        if self.rng.random() < f.p_429:
            return httpx.Response(429, headers={"Retry-After": "0.01"}, json={"error": {"code": "RATE_LIMITED"}})
        if self.rng.random() < f.p_500:
            return httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "flaky"}})
        path = request.url.path
        method = request.method
        if method == "GET" and path == "/v1/ndr":
            return self._list(request)
        m = re.fullmatch(r"/v1/shipments/([^/]+)", path)
        if method == "GET" and m:
            sh = self.shipments.get(m.group(1))
            return httpx.Response(200, json=sh) if sh else self._err(404, "NOT_FOUND", "No such shipment")
        m = re.fullmatch(r"/v1/pincodes/(\w+)", path)
        if method == "GET" and m:
            return httpx.Response(200, json=self._pin(m.group(1)))
        m = re.fullmatch(r"/v1/shipments/([^/]+)/(reattempt|address|payment-mode|rto|opt-out)", path)
        if method == "POST" and m:
            return self._write(request, m.group(1), m.group(2))
        return self._err(404, "NOT_FOUND", path)

    def _pin(self, pin: str) -> dict:
        valid = bool(re.fullmatch(r"[1-9]\d{5}", pin))
        return {"pincode": pin, "valid": valid, "serviceable": valid and not pin.startswith("99")}

    def _list(self, request: httpx.Request) -> httpx.Response:
        q = request.url.params
        if q.get("awb"):
            n = self.ndrs.get(q["awb"])
            data = [n] if n else []
            return httpx.Response(200, json={"data": data, "page": 1, "per_page": 1, "total": len(data), "next_page": None})
        status = q.get("status", "open")
        page, per = int(q.get("page", 1)), int(q.get("per_page", 50))
        items = [n for n in self.ndrs.values() if n.get("status") == status]
        chunk = items[(page - 1) * per: page * per]
        nxt = page + 1 if page * per < len(items) else None
        return httpx.Response(200, json={"data": chunk, "page": page, "per_page": per, "total": len(items), "next_page": nxt})

    def _write(self, request: httpx.Request, awb: str, action: str) -> httpx.Response:
        sh = self.shipments.get(awb)
        if not sh:
            return self._err(404, "NOT_FOUND", "No such shipment")
        key = request.headers.get("Idempotency-Key")
        if key and self.faults.honour_idempotency and key in self.idem:
            return httpx.Response(200, json=self.idem[key])
        body = json.loads(request.content or b"{}")
        if sh["opted_out"] and action != "opt-out":
            return self._err(409, "OPTED_OUT", "Customer opted out of messages")
        now = utcnow().isoformat()
        if action == "reattempt":
            lo, hi = today_ist(), today_ist() + timedelta(days=3)
            d = body.get("date", "")
            if not (lo.isoformat() <= d <= hi.isoformat()) or _is_sunday(d):
                return self._err(422, "BAD_DATE", f"date must be between {lo} and {hi}")
            if body.get("slot") not in ("morning", "afternoon", "evening"):
                return self._err(422, "BAD_SLOT", "slot must be morning|afternoon|evening")
            sh["status"], sh["next_attempt"] = "REATTEMPT_SCHEDULED", {"date": d, "slot": body["slot"]}
            sh["timeline"].append({"at": now, "event": "REATTEMPT_SCHEDULED", "detail": f"{d} {body['slot']}: {body.get('note', '')}"})
        elif action == "address":
            p = self._pin(str(body.get("pincode", "")))
            if not p["serviceable"]:
                return self._err(422, "NOT_SERVICEABLE", "We do not deliver to this pincode")
            sh["address"] = {k: body.get(k) for k in ("line1", "landmark", "city", "pincode")}
            sh["timeline"].append({"at": now, "event": "ADDRESS_UPDATED", "detail": f"{body.get('line1')}, {body.get('pincode')}"})
        elif action == "payment-mode":
            sh["payment_mode"], sh["payment_link"] = "PREPAID_PENDING", f"https://pay.dellivery.example/{awb}"
            sh["timeline"].append({"at": now, "event": "PAYMENT_LINK_SENT", "detail": sh["payment_link"]})
        elif action == "rto":
            sh["status"] = "RTO_CONFIRMED"
            sh["timeline"].append({"at": now, "event": "RTO_CONFIRMED", "detail": body.get("reason", "")})
        elif action == "opt-out":
            sh["opted_out"] = True
            sh["timeline"].append({"at": now, "event": "CUSTOMER_OPTED_OUT", "detail": ""})
        self.writes.append({"awb": awb, "action": action, "payload": body, "key": key})
        resp = {k: sh.get(k) for k in ("awb", "status", "next_attempt", "address", "payment_mode", "payment_link", "opted_out")}
        if key:
            self.idem[key] = resp
        if self.rng.random() < self.faults.p_drop_after_commit:
            if self.faults.drop_as_timeout:
                raise httpx.ReadTimeout("response lost", request=request)
            return httpx.Response(502, json={"error": {"code": "BAD_GATEWAY", "message": "lost"}})
        return httpx.Response(200, json=resp)


def _is_sunday(d: str) -> bool:
    from datetime import date

    try:
        return date.fromisoformat(d).weekday() == 6
    except ValueError:
        return True
