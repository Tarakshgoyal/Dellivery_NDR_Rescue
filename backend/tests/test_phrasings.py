"""How customers actually type dates and times: typos, short forms, explicit dates, clock times,
corrections ("not tomorrow, day after") and things that only look like dates ("4th floor", "Tom")."""
import pytest

from app.nlu import dates

# (text, days from Mon 21 Dec, weekday, slot)
CASES = [
 ("day after", 2, None, None), ("the day after", 2, None, None), ("dayafter", 2, None, None), ("day after tmrw", 2, None, None),
 ("after tomorrow", 2, None, None), ("day aftr tomorrow", 2, None, None), ("day after evening", 2, None, "evening"),
 ("next to next day", 2, None, None), ("2 days", 2, None, None), ("after 2 days", 2, None, None), ("in 2 days evening", 2, None, "evening"),
 ("tomorrow", 1, None, None), ("tmrw evng", 1, None, "evening"), ("tom morning", 1, None, "morning"), ("2mrw", 1, None, None),
 ("tomorrw", 1, None, None), ("tommorow 5pm", 1, None, "evening"), ("tomorrow at 10", 1, None, "morning"), ("tomorrow 10am", 1, None, "morning"),
 ("tomorrow at 2", 1, None, "afternoon"), ("tomorrow after 5", 1, None, "evening"), ("tomorrow before 12", 1, None, "morning"),
 ("tomorrow 17:00", 1, None, "evening"), ("tomorrow 11:30", 1, None, "morning"), ("tomorrow after lunch", 1, None, "afternoon"),
 ("tomorrow post lunch", 1, None, "afternoon"), ("tomorrow first half", 1, None, "morning"), ("tomorrow second half", 1, None, "afternoon"),
 ("tomorrow after office", 1, None, "evening"), ("tomorrow late evening", 1, None, "evening"), ("tomorrow noon", 1, None, "afternoon"),
 ("22", None, None, None), ("22nd", 1, None, None), ("on 22nd", 1, None, None), ("22 dec", 1, None, None), ("dec 22", 1, None, None),
 ("22/12", 1, None, None), ("23rd evening", 2, None, "evening"), ("24th december morning", 3, None, "morning"), ("23-12-2026", 2, None, None),
 ("wednesday", None, 2, None), ("wed evening", None, 2, "evening"), ("tue morning", None, 1, "morning"), ("on tuesday", None, 1, None),
 ("this wednesday", None, 2, None), ("coming thursday", None, 3, None), ("thurs eve", None, 3, "evening"),
 ("kal", 1, None, None), ("kal shaam", 1, None, "evening"), ("kal subah 10 baje", 1, None, "morning"), ("kal dopahar", 1, None, "afternoon"),
 ("parso", 2, None, None), ("parso sham ko", 2, None, "evening"), ("parson", 2, None, None), ("parso 4 baje", 2, None, "evening"),
 ("kal 11 baje", 1, None, "morning"), ("kal lunch ke baad", 1, None, "afternoon"), ("kal office ke baad", 1, None, "evening"),
 ("aaj shaam", 0, None, "evening"), ("budhvar ko", None, 2, None), ("mangal ko subah", None, 1, "morning"),
 ("कल शाम", 1, None, "evening"), ("परसों सुबह", 2, None, "morning"), ("कल दोपहर 2 बजे", 1, None, "afternoon"),
 ("நாளை மாலை", 1, None, "evening"), ("நாளை மறுநாள் காலை", 2, None, "morning"), ("நாளைக்கு மதியம்", 1, None, "afternoon"),
 ("evening", None, None, "evening"), ("evening is fine", None, None, "evening"), ("morning pls", None, None, "morning"),
 ("anytime", None, None, None), ("any time is ok", None, None, None), ("after 6", None, None, "evening"), ("5", None, None, None),
 ("around 3", None, None, "afternoon"), ("by 11", None, None, "morning"), ("between 2 and 4", None, None, "afternoon"),
 ("Tomorrow!!", 1, None, None), ("TOMORROW EVENING", 1, None, "evening"), ("tmrw eve plz", 1, None, "evening"),
 ("can u come tomorrow", 1, None, None), ("come day after in the evening", 2, None, "evening"), ("not today, tomorrow", 1, None, None),
 ("not tomorrow, day after", 2, None, None), ("tomorrow no, parso", 2, None, None),
]

NOT_DATES = ["my flat is 22", "house no 12, near temple", "pincode 560034", "I paid 499", "Tom is my brother", "call me at 9876543210",
       "who won the match", "I didn't order this", "stop", "yes", "no", "ok", "give me discount", "I am outside", "flat 4B tower 2",
       "order 2 items", "Rs 1200 COD", "sector 21", "4th floor", "2nd cross road", "main road", "i will pay online", "sat nagar",
       "mon ami", "send link", "abhi bahar hoon", "1st floor near SBI"]

CORRECTIONS = [
    ("not today, tomorrow", 1, None), ("tomorrow is not possible, day after evening", 2, "evening"), ("kal nahi, parso shaam", 2, "evening"),
    ("evening not morning", None, "evening"), ("morning no, evening", None, "evening"), ("dont come tomorrow, come day after", 2, None),
    ("I am busy tomorrow, day after works", 2, None), ("can you come after 4 tomorrow", 1, "evening"), ("kal ya parso", 2, None),
]


@pytest.mark.parametrize("text,off,wd,slot", CASES)
def test_phrasings(text, off, wd, slot):
    ds = dates.parse(text)
    assert (ds.offset, ds.weekday, ds.slot) == (off, wd, slot)


@pytest.mark.parametrize("text", NOT_DATES)
def test_not_a_date(text):
    assert not dates.parse(text).has_any


@pytest.mark.parametrize("text,off,slot", CORRECTIONS)
def test_last_unnegated_mention_wins(text, off, slot):
    ds = dates.parse(text)
    assert (ds.offset, ds.slot) == (off, slot)


def test_far_explicit_dates_are_out_of_range():
    assert dates.resolve(dates.parse("5 jan")).problem == "out_of_range"
    assert dates.resolve(dates.parse("31st")).problem == "out_of_range"
    assert dates.resolve(dates.parse("27th")).problem == "sunday"
