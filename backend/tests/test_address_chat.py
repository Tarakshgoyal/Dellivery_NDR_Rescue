"""Address chats as customers really write them: "same address", "don't remember the pincode",
"nobody came", and casual yeses like "hnn" / "haanji" / a thumbs-up."""
import pytest

from app.nlu.intents import analyse
from tests.test_features import NDR, _start, setup  # noqa: F401 - fixture reuse

# (text, expecting an address, intent; None = anything but same_address)
CASES = [
 ("same address", True, "same_address"), ("the address is correct", True, "same_address"), ("my address is right only", True, "same_address"),
 ("address was correct, courier didn't call", True, "courier_fault"), ("wahi address hai", True, "same_address"), ("address sahi hai bhai", True, "same_address"),
 ("pata sahi hai", True, "same_address"), ("पता सही है", True, "same_address"), ("वही पता है", True, "same_address"), ("முகவரி சரிதான்", True, "same_address"),
 ("அதே முகவரி", True, "same_address"), ("address galat hai, naya bhejta hoon", True, None),
 ("I don't know the pincode", True, "dont_know"), ("not sure", True, "dont_know"), ("pincode yaad nahi", True, "dont_know"), ("pata nahi", True, "dont_know"),
 ("मुझे पिनकोड याद नहीं", True, "dont_know"), ("பின்கோடு தெரியாது", True, "dont_know"), ("aap check kar lo", True, "dont_know"), ("forgot", True, "dont_know"),
 ("nobody came", False, "courier_fault"), ("koi nahi aaya ghar pe", False, "courier_fault"), ("call nahi aaya mujhe", False, "courier_fault"),
 ("யாரும் வரவில்லை", False, "courier_fault"), ("I was at home whole day", False, "courier_fault"),
 ("hnn", False, "affirm"), ("haan ji", False, "affirm"), ("hmm", False, "affirm"), ("haanji", False, "affirm"), ("yes sir", False, "affirm"),
 ("theek h", False, "affirm"), ("👍", False, "affirm"), ("ok ok", False, "affirm"), ("haaan", False, "affirm"), ("जी हां", False, "affirm"), ("ஆமா", False, "affirm"),
 ("nhi", False, "deny"), ("naa", False, "deny"), ("galat h", False, "deny"), ("nahi galat hai", False, "deny"),
 ("flat 12 3rd main indiranagar 560038", True, "address"), ("house no 5, near metro station", True, "address"), ("560038", True, "address"),
 ("pincode 11006", True, "address"), ("i don't want this, cancel", False, "rto"), ("nahi chahiye", False, "rto"), ("STOP", False, "opt_out"),
]


@pytest.mark.parametrize("text,expect_address,intent", CASES)
def test_intent(text, expect_address, intent):
    got = analyse(text, expect_address=expect_address).intent
    assert got == intent if intent else got != "same_address"


ADDR = {"reason_code": "ADDRESS_ISSUE", "courier_remark": "Address incomplete, house number missing",
        "customer": {**NDR["customer"], "preferred_language": "hi"}}


async def _say(c, cid, text):
    r = await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
    assert r.status_code == 200
    return " ".join(m["text"] for m in r.json()["messages"])


async def test_forgot_pincode_uses_the_one_on_file_after_asking(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBPIN", **ADDR)
    assert "411001" in await _say(c, cid, "vhi address tha mera")  # shows the address on file
    assert "pincode" in (await _say(c, cid, "a4/532 paschim vihar, pune")).lower()
    out = await _say(c, cid, "yaad nhi")
    assert "411001" in out and "samajh nahi" not in out.lower()
    assert "a4/532 paschim vihar" in await _say(c, cid, "hnn")  # confirm card, not a handoff
    await _say(c, cid, "hnn")
    w = fake.writes_for("AWBPIN", "address")
    assert len(w) == 1 and w[0]["payload"]["pincode"] == "411001" and w[0]["payload"]["line1"].startswith("a4/532 paschim vihar")


async def test_same_address_becomes_a_reattempt(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBSAME", **ADDR)
    await _say(c, cid, "address sahi hai")
    await _say(c, cid, "haan")
    await _say(c, cid, "kal shaam")
    await _say(c, cid, "hnn")
    assert fake.writes_for("AWBSAME", "address") == []
    ra = fake.writes_for("AWBSAME", "reattempt")
    assert len(ra) == 1 and ra[0]["payload"]["slot"] == "evening"


async def test_unknown_pincode_twice_goes_to_desk(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBPIN2", **ADDR)
    await _say(c, cid, "flat 9, sector 4, pune")
    await _say(c, cid, "pata nahi")
    out = await _say(c, cid, "nahi, woh nahi hai")
    assert "pincode" in out.lower()
    d = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert d["ctx"]["handoff_reason"] == "pincode_unknown" and fake.writes_for("AWBPIN2") == []


async def test_nobody_came_adds_a_call_first_note(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBFAULT")
    assert "call" in (await _say(c, cid, "koi nahi aaya, main ghar pe tha")).lower()
    await _say(c, cid, "kal subah")
    await _say(c, cid, "haanji")
    ra = fake.writes_for("AWBFAULT", "reattempt")
    assert len(ra) == 1 and "call before delivering" in ra[0]["payload"]["note"]


async def test_early_confusion_does_not_count_at_confirm(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBSTRK")
    await _say(c, cid, "hmm what")
    await _say(c, cid, "??")
    await _say(c, cid, "kal shaam")
    await _say(c, cid, "theek h")
    assert len(fake.writes_for("AWBSTRK", "reattempt")) == 1


async def test_new_area_with_unknown_pincode_goes_to_desk(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBAREA", **ADDR)
    await _say(c, cid, "a4/532 paschim vihar")  # a different city from the one on file (Pune)
    out = await _say(c, cid, "yaad nhi")
    assert "411001" not in out and "pincode" in out.lower()
    d = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert d["ctx"]["handoff_reason"] == "pincode_unknown"
