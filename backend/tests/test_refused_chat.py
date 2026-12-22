"""Refused-at-door chats where the customer keeps saying "no" to every question.

Seen live: "nhi" (don't want) -> "should we return it?" -> "no" -> "which day?" -> "nhi" -> back to
"should we return it?" forever. Now a "no" to returning is acknowledged, a further "no" gets an
explicit 1 = deliver / 2 = cancel choice, and anything still unclear goes to the desk."""
import pytest

from tests.test_address_chat import _say
from tests.test_features import NDR, _start, setup  # noqa: F401 - fixture reuse

REF = {"reason_code": "CUSTOMER_REFUSED", "courier_remark": "Customer refused at door",
       "customer": {**NDR["customer"], "preferred_language": "hi"}}


async def _ctx(c, cid):
    return (await c.get(f"/api/ops/conversations/{cid}")).json()["ctx"]


async def test_no_no_no_never_loops(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBREF1", **REF)
    assert "cancel" in (await _say(c, cid, "nhi")).lower()           # confirm the return
    out = await _say(c, cid, "no")
    assert "cancel nahi" in out.lower()                              # "won't cancel, will deliver again"
    out = await _say(c, cid, "nhi")
    assert "1" in out and "2" in out                                 # explicit choice, not the return question again
    out = await _say(c, cid, "nhi")
    assert (await _ctx(c, cid))["handoff_reason"] == "conflicting_answers"
    assert fake.writes_for("AWBREF1") == []


@pytest.mark.parametrize("pick,action", [("1", "reattempt"), ("deliver kar do", "reattempt"), ("kal shaam", "reattempt"),
                                         ("2", "rto"), ("cancel", "rto"), ("nahi chahiye", "rto")])
async def test_choice_is_followed(setup, pick, action):  # noqa: F811
    fake, c = setup
    awb = f"AWBREF{abs(hash(pick)) % 10000}"
    cid = await _start(c, fake, awb, **REF)
    for t in ("nhi", "no", "nhi"):
        await _say(c, cid, t)
    await _say(c, cid, pick)
    if action == "reattempt":
        if pick != "kal shaam":
            await _say(c, cid, "kal shaam")
        await _say(c, cid, "haan")
    else:
        await _say(c, cid, "haan")
    assert len(fake.writes_for(awb, action)) == 1
    other = "rto" if action == "reattempt" else "reattempt"
    assert fake.writes_for(awb, other) == []


async def test_picked_cancel_then_no_goes_to_desk(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBREF9", **REF)
    for t in ("nhi", "no", "nhi", "2", "nahi"):
        await _say(c, cid, t)
    assert (await _ctx(c, cid))["handoff_reason"] == "conflicting_answers"
    assert fake.writes_for("AWBREF9") == []


async def test_plain_refused_yes_still_returns(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBREF8", **REF)
    await _say(c, cid, "nahi chahiye")
    await _say(c, cid, "haan")
    assert len(fake.writes_for("AWBREF8", "rto")) == 1
