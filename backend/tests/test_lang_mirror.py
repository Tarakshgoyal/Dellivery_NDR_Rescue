"""The bot answers in the customer's language, even for short Hinglish replies full of English loanwords."""
import pytest

from app.nlu.lang import detect
from tests.test_address_chat import _say
from tests.test_features import NDR, _start, setup  # noqa: F401 - fixture reuse


@pytest.mark.parametrize("text,fallback,lang", [
    ("upi karungi", "en", "hinglish"), ("hnn upi", "en", "hinglish"), ("online kar dunga", "en", "hinglish"),
    ("link bhejiye", "en", "hinglish"), ("gpay karegi", "en", "hinglish"), ("order cancel karo", "en", "hinglish"),
    ("cash ready nahi tha", "en", "hinglish"), ("kal morning aana", "en", "hinglish"),
    ("i want to cancel the order", "en", "en"), ("please deliver tomorrow evening", "en", "en"), ("my address is wrong", "en", "en"),
    ("challenge accepted", "en", "en"), ("do it", "en", "en"), ("yes send link", "en", "en"),
    ("tomorrow evening", "hinglish", "hinglish"), ("send link", "hinglish", "hinglish"),
])
def test_detect(text, fallback, lang):
    assert detect(text, fallback)[0] == lang


async def test_cod_chat_switches_to_hinglish(setup):  # noqa: F811
    fake, c = setup
    cid = await _start(c, fake, "AWBUPI", reason_code="COD_NOT_READY", customer={**NDR["customer"], "preferred_language": "en"})
    out = await _say(c, cid, "upi karungi")
    assert "Shall I go ahead" not in out
    done = await _say(c, cid, "hnn upi")
    assert "Done!" not in done
    assert len(fake.writes_for("AWBUPI", "payment-mode")) == 1
