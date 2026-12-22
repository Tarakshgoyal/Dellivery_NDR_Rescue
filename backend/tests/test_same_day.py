"""Same-day re-attempts: a slot that has already started can't be booked, and late at night
'today' rolls to the next delivery day (never a Sunday)."""
from datetime import date, datetime

from app import clock
from app.clock import open_slots, valid_reattempt_dates
from app.nlu import dates
from tests.test_features import NDR, _start, setup  # noqa: F401 - fixture reuse


def _at(iso: str) -> None:
    clock.freeze(datetime.fromisoformat(iso))


def test_open_slots_by_hour():
    d = date(2026, 12, 21)
    assert open_slots(d, datetime.fromisoformat("2026-12-21T08:30:00+05:30")) == ["morning", "afternoon", "evening"]
    assert open_slots(d, datetime.fromisoformat("2026-12-21T10:00:00+05:30")) == ["afternoon", "evening"]
    assert open_slots(d, datetime.fromisoformat("2026-12-21T15:59:00+05:30")) == ["evening"]
    assert open_slots(d, datetime.fromisoformat("2026-12-21T21:19:00+05:30")) == []
    assert open_slots(date(2026, 12, 22), datetime.fromisoformat("2026-12-21T21:19:00+05:30")) == ["morning", "afternoon", "evening"]


def test_today_dropped_from_valid_dates_at_night():
    _at("2026-12-21T21:19:00+05:30")  # Monday night
    assert valid_reattempt_dates()[0] == date(2026, 12, 22)
    r = dates.resolve(dates.parse("today"))
    assert not r.ok and r.problem == "today_closed" and r.suggestion == date(2026, 12, 22)


def test_saturday_night_skips_sunday():
    _at("2026-12-26T21:00:00+05:30")  # Saturday night
    r = dates.resolve(dates.parse("aaj"))
    assert r.problem == "today_closed" and r.suggestion == date(2026, 12, 28)


async def _say(c, cid, text):
    r = await c.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
    assert r.status_code == 200
    return " ".join(m["text"] for m in r.json()["messages"])


async def test_late_night_today_evening_is_moved_to_tomorrow(setup):  # noqa: F811
    fake, c = setup
    _at("2026-12-21T21:19:00+05:30")
    cid = await _start(c, fake, "AWBNIGHT")
    out = await _say(c, cid, "today")
    assert "22 Dec" in out and "already done" in out
    out = await _say(c, cid, "evening")
    assert "22 Dec" in out and "evening" in out and "correct" in out
    await _say(c, cid, "yes")
    ra = fake.writes_for("AWBNIGHT", "reattempt")
    assert len(ra) == 1 and ra[0]["payload"]["date"] == "2026-12-22" and ra[0]["payload"]["slot"] == "evening"


async def test_passed_slot_today_offers_remaining(setup):  # noqa: F811
    fake, c = setup
    _at("2026-12-21T13:00:00+05:30")
    cid = await _start(c, fake, "AWBNOON")
    out = await _say(c, cid, "aaj subah")
    assert "evening" in out.lower() or "shaam" in out.lower()
    assert "correct" not in out.lower()
    out = await _say(c, cid, "shaam")
    assert "21 Dec" in out and "shaam" in out.lower()


async def test_open_slot_today_still_books(setup):  # noqa: F811
    fake, c = setup
    _at("2026-12-21T10:00:00+05:30")
    cid = await _start(c, fake, "AWBDAY")
    out = await _say(c, cid, "today evening")
    assert "21 Dec" in out and "evening" in out


async def test_late_night_today_with_time_offers_tomorrow_same_time(setup):  # noqa: F811
    fake, c = setup
    _at("2026-12-21T21:30:00+05:30")
    cid = await _start(c, fake, "AWBNIGHT2")
    out = await _say(c, cid, "Come today after 5 pm")
    assert "22 Dec" in out and "evening" in out and "(Yes/No)" in out
    await _say(c, cid, "ok")
    ra = fake.writes_for("AWBNIGHT2", "reattempt")
    assert len(ra) == 1 and ra[0]["payload"] == {**ra[0]["payload"], "date": "2026-12-22", "slot": "evening"}


async def test_day_after_at_night_after_today_closed(setup):  # noqa: F811
    fake, c = setup
    _at("2026-12-21T21:33:00+05:30")
    cid = await _start(c, fake, "AWBDA")
    await _say(c, cid, "today")
    out = await _say(c, cid, "day after")
    assert "23 Dec" in out
    out = await _say(c, cid, "evening")
    assert "23 Dec" in out and "(Yes/No)" in out


async def test_never_the_same_question_three_times(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBLOOP")
    first = await _say(c, cid, "ok i want it")
    second = await _say(c, cid, "yes")
    assert second.endswith(first) and second != first  # same question, now with an example
    third = await _say(c, cid, "yes")
    assert "support team" in third
    d = (await c.get(f"/api/ops/conversations/{cid}")).json()
    assert d["ctx"]["state"] == "handoff" and d["ctx"]["handoff_reason"] == "stuck_repeating_question"


async def test_night_prompt_offers_only_bookable_days(setup):  # noqa: F811
    fake, c = setup
    _at("2026-12-21T21:33:00+05:30")
    fake.add_ndr({**NDR, "awb": "AWBOPT", "ndr_id": "N-OPT"})
    r = await c.post("/api/eval/conversations", json={"awb": "AWBOPT", "tms_api_key": "k1"})
    text = r.json()["messages"][0]["text"]
    assert "(tomorrow / day after / Thu)" in text and "today" not in text
