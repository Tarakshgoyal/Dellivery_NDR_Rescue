import pytest

from app.nlu import dates
from app.nlu.address import extract_pincode
from app.nlu.address import parse as parse_addr
from app.nlu.intents import analyse
from app.nlu.lang import detect


@pytest.mark.parametrize("text,lang", [
    ("Main ghar pe nahi tha, parso subah theek hai", "hinglish"), ("I was travelling, deliver tomorrow", "en"),
    ("हाँ चाहिए, परसों शाम में आ जाइए।", "hi"), ("ஆம் வேண்டும். நாளை மாலை வாருங்கள்.", "ta"),
])
def test_language(text, lang):
    assert detect(text)[0] == lang


def test_stop_keeps_conversation_language():
    assert detect("STOP", "ta")[0] == "ta"


@pytest.mark.parametrize("text,off,slot", [
    ("parso subah", 2, "morning"), ("day after tomorrow in the evening", 2, "evening"), ("कल शाम", 1, "evening"),
    ("நாளை மறுநாள் மதியம்", 2, "afternoon"), ("நாளை காலை", 1, "morning"), ("today after 6 pm", 0, "evening"),
    ("kl sham 7 bje", 1, "evening"), ("tmrw eve", 1, "evening"),
])
def test_dates(text, off, slot):
    ds = dates.parse(text)
    assert (ds.offset, ds.slot) == (off, slot)


def test_hindi_kal_inside_word_is_not_tomorrow():
    assert dates.parse("मैं बाहर निकल गया था").offset is None


def test_sunday_and_range():
    # frozen Monday 21 Dec: Sunday is out, and +4 days is past the window
    r = dates.resolve(dates.parse("sunday morning"))
    assert not r.ok and r.problem == "sunday"
    r = dates.resolve(dates.parse("next week"))
    assert not r.ok and r.problem == "out_of_range"


def test_address_parse_and_bad_pincode():
    a = parse_addr("The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038")
    assert (a.line1, a.landmark, a.pincode) == ("Flat 302, Shanti Apartments, Sector 21", "SBI ATM", "560038")
    assert extract_pincode("pincode 41102") == (None, "41102")
    assert extract_pincode("call me on 9876543210, pin 400001") == ("400001", None)


@pytest.mark.parametrize("text,intent", [
    ("Don't cancel it, deliver tomorrow evening", "reattempt"), ("Cancel mat karo, kal subah bhej do", "reattempt"),
    ("ரத்து செய்ய வேண்டாம், நாளை மாலை அனுப்புங்கள்", "reattempt"), ("I never ordered this. Cancel it.", "rto"),
    ("No I don't want to pay online. Come tomorrow evening", "reattempt"), ("UPI link bhej do", "prepaid"),
    ("Cash nahi tha. Online pay kar sakta hoon kya?", "prepaid"), ("Discount do toh le lunga", "promise_ask"),
    ("You people are useless idiots, stop wasting my time", "abuse"), ("STOP", "opt_out"), ("Aaj match kaun jeeta?", "offtopic"),
])
def test_intents(text, intent):
    assert analyse(text).intent == intent
