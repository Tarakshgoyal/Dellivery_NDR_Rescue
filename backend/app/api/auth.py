"""Ops console access control.

The ops API can write to the TMS, change brand rules and open demo NDRs, so on a public deploy it
must not be open. Set OPS_TOKEN and every /api/ops and /api/metrics call needs it, as the
X-Ops-Token header (or `Authorization: Bearer`). EventSource cannot send headers, so the live
stream also accepts ?token=; the log scrubber masks it in access logs.

The customer chat (/api/chat, keyed by an unguessable per-conversation token) and the eval hooks
(behind EVAL_HOOKS_ENABLED, keyed by the caller's own TMS key) are deliberately not behind this.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

from fastapi import APIRouter, Header, HTTPException, Query

from ..config import get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])
REVIEWER_PREFIX = "rv1."


def auth_required() -> bool:
    return bool(get_settings().ops_token)


def reviewer_token() -> str:
    """Derived from OPS_TOKEN, so the admin token itself is never handed out; rotating OPS_TOKEN revokes it."""
    key = get_settings().ops_token.encode()
    return REVIEWER_PREFIX + hmac.new(key, b"reviewer-console-access", hashlib.sha256).hexdigest()[:32]


@router.get("/info")
async def auth_info():
    st = get_settings()
    return {"auth_required": auth_required(), "reviewer_access": bool(st.reviewer_access and st.ops_token)}


@router.post("/reviewer")
async def reviewer_login():
    st = get_settings()
    if not (st.reviewer_access and st.ops_token):
        raise HTTPException(404, "reviewer access is off")
    return {"token": reviewer_token(), "role": "reviewer"}


def require_ops(x_ops_token: str | None = Header(default=None), authorization: str | None = Header(default=None),
                token: str | None = Query(default=None, include_in_schema=False)) -> None:
    expected = get_settings().ops_token
    if not expected:
        return
    given = x_ops_token or token or ""
    if not given and authorization and authorization.lower().startswith("bearer "):
        given = authorization[7:].strip()
    if given and get_settings().reviewer_access and given.startswith(REVIEWER_PREFIX) \
            and secrets.compare_digest(given.encode(), reviewer_token().encode()):
        return
    if not given or not secrets.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(401, "ops token required", headers={"WWW-Authenticate": "Bearer"})
