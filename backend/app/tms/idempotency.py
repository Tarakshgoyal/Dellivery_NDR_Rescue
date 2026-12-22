"""Deterministic idempotency keys + 'did my write actually land?' checks.

The key is a hash of (tenant, ndr_id, action, canonical payload): a retry, a process restart
or a duplicate customer message all produce the SAME key, so the TMS dedupes them. When a
response is lost we also read the shipment back and look for the effect before re-sending.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def tenant_of(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()[:12]


def canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def idempotency_key(tenant: str, ndr_id: str, action: str, payload: dict[str, Any]) -> str:
    raw = f"{tenant}|{ndr_id}|{action}|{canonical(payload)}"
    return "ndr-" + hashlib.sha256(raw.encode()).hexdigest()[:40]


def _norm(s: Any) -> str:
    return " ".join(str(s or "").lower().split())


def effect_present(action: str, payload: dict[str, Any], shipment: dict[str, Any] | None) -> bool:
    """True if the shipment already reflects this write (used after a lost response)."""
    if not shipment:
        return False
    if action == "reattempt":
        na = shipment.get("next_attempt") or {}
        return na.get("date") == payload.get("date") and na.get("slot") == payload.get("slot")
    if action == "address":
        addr = shipment.get("address") or {}
        return str(addr.get("pincode")) == str(payload.get("pincode")) and _norm(addr.get("line1")) == _norm(payload.get("line1"))
    if action == "payment-mode":
        return str(shipment.get("payment_mode", "")).upper().startswith("PREPAID")
    if action == "rto":
        return str(shipment.get("status", "")).upper().startswith("RTO")
    if action == "opt-out":
        return bool(shipment.get("opted_out"))
    return False
