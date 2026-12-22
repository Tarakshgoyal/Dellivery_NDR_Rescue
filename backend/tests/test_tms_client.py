from datetime import datetime

import pytest

from app import clock
from app.tms.client import TMSClient
from app.tms.idempotency import idempotency_key
from eval.fake_tms import FakeTMS, Faults

NDR = {"ndr_id": "N1", "awb": "A1", "brand": "boAt", "reason_code": "CUSTOMER_NOT_REACHABLE", "attempted_at": "2026-12-20T10:00:00Z",
       "cod_amount": 399, "customer": {"name": "X", "phone": "9999999999", "preferred_language": "en"},
       "address": {"line1": "1 Road", "city": "Pune", "pincode": "411001"}}


@pytest.fixture(autouse=True)
def frozen():
    clock.freeze(datetime.fromisoformat("2026-12-21T10:00:00+05:30"))  # a Monday
    yield
    clock.freeze(None)


def mk(fake, **kw):
    return TMSClient("http://tms", "k", transport=fake.transport(), backoff_base=0.001, backoff_cap=0.002, **kw)


async def test_lost_response_never_double_books_even_without_server_dedupe():
    fake = FakeTMS(Faults(p_drop_after_commit=1.0, honour_idempotency=False))
    fake.add_ndr(NDR)
    c = mk(fake)
    payload = {"date": "2026-12-22", "slot": "evening", "note": "x"}
    res = await c.write("reattempt", "A1", payload, idempotency_key("t", "N1", "reattempt", payload))
    assert res.status == "verified_after_loss"
    assert len(fake.writes_for("A1", "reattempt")) == 1


async def test_flaky_500s_and_lost_responses_with_dedupe():
    for seed in range(30):
        fake = FakeTMS(Faults(p_500=0.4, p_drop_after_commit=0.5, seed=seed, drop_as_timeout=seed % 2 == 0))
        fake.add_ndr(NDR)
        c = mk(fake, max_attempts=12)
        payload = {"date": "2026-12-23", "slot": "morning", "note": "x"}
        k = idempotency_key("t", "N1", "reattempt", payload)
        res = await c.write("reattempt", "A1", payload, k)
        # duplicate delivery of the same customer turn: same key again
        res2 = await c.write("reattempt", "A1", payload, k)
        assert res.ok and res2.ok, (seed, res.log, res2.log)
        assert len(fake.writes_for("A1", "reattempt")) == 1, seed


async def test_business_errors_are_not_retried():
    fake = FakeTMS()
    fake.add_ndr(NDR)
    c = mk(fake)
    res = await c.write("reattempt", "A1", {"date": "2026-12-27", "slot": "evening"}, "k1")  # Sunday
    assert res.status == "failed_business" and res.error_code == "BAD_DATE" and res.attempts == 1


async def test_429_is_honoured_and_pagination_complete():
    fake = FakeTMS(Faults(p_429=0.3, p_500=0.2))
    for i in range(123):
        fake.add_ndr({**NDR, "ndr_id": f"N{i}", "awb": f"A{i}"})
    c = mk(fake, max_attempts=15)
    seen = []
    async for _, items in c.iter_ndrs(per_page=50):
        seen += [i["awb"] for i in items]
    assert len(seen) == 123 and len(set(seen)) == 123
    assert c.limiter.throttled_429 > 0


async def test_rate_limiter_window():
    from app.tms.ratelimit import RateLimitTimeout, SlidingWindowLimiter
    t = [0.0]
    lim = SlidingWindowLimiter(rate=3, window_s=60, reserve=1, clock=lambda: t[0])
    for _ in range(3):
        await lim.acquire(0)
    with pytest.raises(RateLimitTimeout):
        await lim.acquire(0, deadline=1.0)
    assert lim.snapshot()["used_in_window"] == 3
