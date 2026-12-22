"""Resilient async client for the Dellivery TMS sandbox.

- per-key sliding-window rate limit (+ 429 Retry-After pause)
- retries with exponential backoff + full jitter on 5xx / timeouts / connection errors
- pagination helper that follows next_page
- writes: Idempotency-Key header, and after an ambiguous failure (5xx/timeout) we READ the
  shipment back and only re-send (with the same key) if the effect is not there yet.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from .idempotency import effect_present
from .ratelimit import RateLimitTimeout, SlidingWindowLimiter

log = logging.getLogger("tms")

WRITE_PATHS = {
    "reattempt": "/v1/shipments/{awb}/reattempt",
    "address": "/v1/shipments/{awb}/address",
    "payment-mode": "/v1/shipments/{awb}/payment-mode",
    "rto": "/v1/shipments/{awb}/rto",
    "opt-out": "/v1/shipments/{awb}/opt-out",
}


class TMSError(Exception):
    pass


class TMSBusinessError(TMSError):
    """A 4xx the TMS meant (bad date, pincode not serviceable, opted out...). Never retried."""

    def __init__(self, status: int, code: str, message: str, body: Any = None):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.body = status, code, message, body


class TMSUnavailable(TMSError):
    """Gave up after retries / deadline. The outcome of a write is UNKNOWN."""


class _Retryable(Exception):
    def __init__(self, reason: str, retry_after: float | None = None):
        super().__init__(reason)
        self.reason, self.retry_after = reason, retry_after


@dataclass
class WriteResult:
    status: str  # succeeded | verified_after_loss | failed_business | unknown
    body: Any = None
    error_code: str | None = None
    error_message: str | None = None
    attempts: int = 0
    log: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("succeeded", "verified_after_loss")


@dataclass
class ClientStats:
    requests: int = 0
    retries: int = 0
    server_errors: int = 0
    transport_errors: int = 0
    lost_writes_verified: int = 0
    writes: int = 0


class TMSClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        rate_per_min: int = 28,
        timeout_s: float = 12.0,
        max_attempts: int = 6,
        backoff_base: float = 0.5,
        backoff_cap: float = 8.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ):
        self.api_key = api_key
        self.limiter = SlidingWindowLimiter(rate=rate_per_min)
        self.max_attempts = max_attempts
        self.backoff_base, self.backoff_cap = backoff_base, backoff_cap
        self._sleep = sleep
        self.stats = ClientStats()
        self._http = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout_s,
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": "ndr-rescue/1.0"},
            transport=transport,
        )
        self._pin_cache: dict[str, tuple[float, dict]] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ core
    def _backoff(self, attempt: int) -> float:
        return random.uniform(0, min(self.backoff_cap, self.backoff_base * (2**attempt)))

    async def _once(self, method: str, path: str, *, json: Any = None, params: dict | None = None,
                    headers: dict | None = None, priority: int = 1, deadline: float | None = None) -> Any:
        try:
            await self.limiter.acquire(priority, deadline)
        except RateLimitTimeout as e:
            raise _Retryable(f"rate-limit: {e}") from e
        self.stats.requests += 1
        try:
            r = await self._http.request(method, path, json=json, params=params, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            self.stats.transport_errors += 1
            raise _Retryable(f"transport: {type(e).__name__}") from e
        if r.status_code == 429:
            ra = _float(r.headers.get("Retry-After"), 5.0)
            self.limiter.pause(ra)
            raise _Retryable("429", retry_after=ra)
        if r.status_code >= 500:
            self.stats.server_errors += 1
            raise _Retryable(f"http {r.status_code}")
        body = _json(r)
        if r.status_code >= 400:
            err = (body or {}).get("error", {}) if isinstance(body, dict) else {}
            raise TMSBusinessError(r.status_code, err.get("code", str(r.status_code)), err.get("message", r.text[:200]), body)
        return body

    async def request(self, method: str, path: str, *, priority: int = 1, budget_s: float = 30.0, **kw) -> Any:
        """Read-style request with retries. Raises TMSBusinessError or TMSUnavailable."""
        deadline = time.monotonic() + budget_s
        last = "?"
        for attempt in range(self.max_attempts):
            try:
                return await self._once(method, path, priority=priority, deadline=deadline, **kw)
            except _Retryable as e:
                last = e.reason
                self.stats.retries += 1
                delay = e.retry_after if e.retry_after is not None else self._backoff(attempt)
                if time.monotonic() + delay > deadline:
                    break
                log.info("tms retry %s %s after %s (%.2fs)", method, path, e.reason, delay)
                await self._sleep(delay)
        raise TMSUnavailable(f"{method} {path} failed after retries ({last})")

    # ----------------------------------------------------------------- reads
    async def list_ndrs(self, status: str = "open", page: int = 1, per_page: int = 50, priority: int = 2) -> dict:
        return await self.request("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": per_page}, priority=priority, budget_s=60)

    async def iter_ndrs(self, status: str = "open", per_page: int = 50, start_page: int = 1) -> AsyncIterator[tuple[int, list[dict]]]:
        page: int | None = start_page
        while page:
            body = await self.list_ndrs(status, page, per_page)
            yield page, body.get("data", [])
            page = body.get("next_page")

    async def get_ndr(self, awb: str) -> dict | None:
        body = await self.request("GET", "/v1/ndr", params={"awb": awb}, priority=0)
        data = body.get("data", []) if isinstance(body, dict) else []
        return data[0] if data else None

    async def get_shipment(self, awb: str, priority: int = 0, budget_s: float = 20.0) -> dict:
        return await self.request("GET", f"/v1/shipments/{awb}", priority=priority, budget_s=budget_s)

    async def pincode(self, pin: str) -> dict:
        hit = self._pin_cache.get(pin)
        if hit and time.monotonic() - hit[0] < 86400:
            return hit[1]
        body = await self.request("GET", f"/v1/pincodes/{pin}", priority=0, budget_s=20)
        self._pin_cache[pin] = (time.monotonic(), body)
        return body

    async def create_sandbox_ndr(self, reason_code: str, language: str, customer_name: str) -> dict:
        return await self.request("POST", "/v1/sandbox/ndr", json={"reason_code": reason_code, "language": language, "customer_name": customer_name})

    async def register_webhook(self, url: str) -> dict:
        return await self.request("POST", "/v1/webhooks", json={"url": url})

    # ---------------------------------------------------------------- writes
    async def write(self, action: str, awb: str, payload: dict, idem_key: str, budget_s: float = 45.0) -> WriteResult:
        path = WRITE_PATHS[action].format(awb=awb)
        deadline = time.monotonic() + budget_s
        res = WriteResult(status="unknown")
        ambiguous = False
        self.stats.writes += 1
        for attempt in range(self.max_attempts + 2):
            res.attempts = attempt + 1
            if ambiguous:
                # A previous attempt may have committed. Look before we leap.
                try:
                    sh = await self.get_shipment(awb, budget_s=max(3.0, min(15.0, deadline - time.monotonic())))
                    if effect_present(action, payload, sh):
                        self.stats.lost_writes_verified += 1
                        res.status, res.body = "verified_after_loss", sh
                        res.log.append("effect found on read-back; not re-sending")
                        return res
                    res.log.append("effect not found; re-sending with same key")
                except TMSError as e:
                    res.log.append(f"read-back failed ({e}); re-sending with same key")
            try:
                body = await self._once("POST", path, json=payload, headers={"Idempotency-Key": idem_key}, priority=0, deadline=deadline)
                res.status, res.body = "succeeded", body
                res.log.append(f"attempt {attempt + 1}: ok")
                return res
            except TMSBusinessError as e:
                if e.status == 409 and e.code != "OPTED_OUT" and ambiguous:
                    # Conflict after an ambiguous attempt usually means our first try landed.
                    try:
                        sh = await self.get_shipment(awb)
                        if effect_present(action, payload, sh):
                            res.status, res.body = "verified_after_loss", sh
                            return res
                    except TMSError:
                        pass
                res.status, res.error_code, res.error_message, res.body = "failed_business", e.code, e.message, e.body
                res.log.append(f"attempt {attempt + 1}: business error {e.code}")
                return res
            except _Retryable as e:
                ambiguous = ambiguous or e.reason != "429" and not e.reason.startswith("rate-limit")
                self.stats.retries += 1
                res.log.append(f"attempt {attempt + 1}: {e.reason}")
                delay = e.retry_after if e.retry_after is not None else self._backoff(attempt)
                if time.monotonic() + delay > deadline:
                    break
                await self._sleep(delay)
        res.status = "unknown"
        res.log.append("budget exhausted; outcome unknown, reconciler will finish it")
        return res


def _float(v: Any, default: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _json(r: httpx.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        return {"raw": r.text[:500]}
