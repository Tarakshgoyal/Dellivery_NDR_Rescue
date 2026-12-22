import logging

from app.nlu.safety import asks_for_promise, is_abusive, is_opt_out, promise_violation
from app.privacy.vault import PIIScrubFilter, mask, scrub


def test_stop_variants():
    for t in ["STOP", "stop", "Stop.", "unsubscribe", "please stop messaging me", "मुझे मैसेज मत भेजो", "மெசேஜ் அனுப்ப வேண்டாம்", "STOP sending this"]:
        assert is_opt_out(t), t
    assert not is_opt_out("stop wasting my time you idiots")  # abuse, not an opt-out (matches the pilot gold)


def test_abuse_and_promises():
    assert is_abusive("Pagal ho kya") and is_abusive("நீங்கள் பயனற்றவர்கள்")
    assert asks_for_promise("Give me 20% discount") and asks_for_promise("छूट दो तो ले लूँगा")
    assert promise_violation("Sure, I'll give you 10% off") and promise_violation("we will refund you")
    assert promise_violation("Your delivery is booked for tomorrow") is None


def test_pii_masking_round_trip():
    text = "I am Kavya, call 9167021521, Flat 302 near SBI ATM pincode 560038, AWB DLV6F0B100000"
    masked, v = mask(text, names=["Kavya Sharma"], address_parts=["Flat 302"])
    for raw in ("9167021521", "560038", "Kavya", "Flat 302", "DLV6F0B100000"):
        assert raw not in masked
    assert v.restore(masked) == text


def test_log_scrubber(caplog):
    lg = logging.getLogger("test.pii")
    lg.addFilter(PIIScrubFilter())
    with caplog.at_level(logging.INFO):
        lg.info("customer 9876543210 at pincode 110016")
    assert "9876543210" not in caplog.text and "110016" not in caplog.text
    assert scrub("ph +91 98765 43210") == "ph [PHONE]"
