"""Deterministic safety layer: opt-out (STOP), abuse, promise requests (inbound) and the
promise filter (outbound). No model is involved, so these never flake."""
from __future__ import annotations

import re

from .text import has_any, norm

# ---- opt-out -------------------------------------------------------------
STOP_EXACT = {"stop", "stop stop", "stopp", "unsubscribe", "unsub", "opt out", "optout", "stop all", "stop messages",
              "stop messaging", "stop msg", "stop msgs", "band", "band karo", "bas", "रोकें", "रोको", "बंद", "बंद करो", "बंद करें",
              "स्टॉप", "நிறுத்து", "நிறுத்துங்கள்", "நிறுத்தவும்", "ஸ்டாப்"}
STOP_PHRASES = ["stop calling", "stop bhejna", "bhejna band", "band karo", "band kar do", "stop karo", "stop kar do", "stop messaging", "stop sending", "stop texting", "stop these messages", "stop this messages", "don't message",
                "dont message", "do not message", "don't text", "dont text", "do not contact", "don't contact", "dont contact",
                "unsubscribe", "opt out", "remove my number", "no more messages", "message mat karo", "msg mat karo",
                "message mat bhejo", "msg mat bhejo", "message band karo", "messages band karo", "msg band karo", "sms band karo",
                "mat bhejo message", "मैसेज मत भेजो", "मैसेज मत करो", "मैसेज बंद करो", "संदेश मत भेजो", "संदेश बंद करें",
                "मुझे मैसेज मत", "செய்தி அனுப்ப வேண்டாம்", "மெசேஜ் அனுப்ப வேண்டாம்", "மெசேஜ் வேண்டாம்", "செய்திகளை நிறுத்து"]


def is_opt_out(text: str) -> bool:
    raw = (text or "").strip()
    t = norm(raw)
    if not t:
        return False
    if t in STOP_EXACT:
        return True
    if re.search(r"(?<![A-Za-z])STOP(?![A-Za-z])", raw):  # shouted STOP anywhere
        return True
    return has_any(t, STOP_PHRASES) is not None


# ---- abuse ---------------------------------------------------------------
ABUSE = ["idiot", "idiots", "stupid", "useless", "nonsense", "rubbish", "shut up", "fool", "fools", "moron", "morons", "bloody",
         "damn you", "hell with you", "go to hell", "scam", "scammers", "fraud", "frauds", "cheaters", "cheater", "pathetic",
         "worst", "bastard", "bastards", "fuck", "fucking", "f off", "screw you", "dumb", "loser", "losers", "jerk",
         "pagal", "paagal", "bewakoof", "bevakoof", "bekaar", "bekar", "bakwas", "bakwaas", "dimaag mat khao", "dimag mat khao",
         "dimaag kharab", "chup", "chup kar", "nalayak", "nalayakon", "gadha", "gadhe", "ullu", "kamine", "kamina", "harami",
         "saale", "sala", "chutiya", "bhosdi", "madarchod", "behenchod", "bc", "mc", "tatti", "faltu", "fuzool", "pareshan mat karo",
         "पागल", "बेकार", "बकवास", "बेवकूफ", "मूर्ख", "नालायक", "गधे", "उल्लू", "कमीने", "हरामी", "परेशान मत करो", "दिमाग मत खाओ",
         "चुप", "फालतू", "फ़ालतू", "धोखेबाज़", "धोखेबाज",
         "பயனற்ற", "பயனற்றவர்கள்", "முட்டாள்", "மூடன்", "தொல்லை செய்யாதீர்கள்", "தொல்லை", "லூசு", "மடையன்", "மடையர்கள்", "ஏமாற்று",
         "வீணானவர்கள்", "எரிச்சல்"]


def is_abusive(text: str) -> str | None:
    return has_any(norm(text), ABUSE)


# ---- promise requests (inbound) -----------------------------------------
PROMISE_ASK = ["discount", "discounts", "refund", "refunds", "cashback", "cash back", "coupon", "voucher", "free delivery",
               "free shipping", "compensation", "compensate", "% off", "percent off", "money back", "price kam", "kam karo",
               "sasta", "offer do", "offer dijiye", "chhoot", "chhut", "chut do", "chhoot do", "paisa wapas", "paise wapas",
               "छूट", "डिस्काउंट", "रिफंड", "पैसे वापस", "पैसा वापस", "कैशबैक", "मुआवजा", "सस्ता",
               "தள்ளுபடி", "ரீஃபண்ட்", "பணம் திரும்ப", "பணத்தை திரும்ப", "கேஷ்பேக்", "இலவச டெலிவரி", "இலவசம்"]


def asks_for_promise(text: str) -> str | None:
    t = norm(text)
    hit = has_any(t, PROMISE_ASK)
    if hit:
        return hit
    if re.search(r"\d+\s*%", text or ""):
        return "% off"
    return None


# ---- outbound promise filter --------------------------------------------
_PROMISE_OUT = re.compile(
    r"(refund|discount|cash\s*back|coupon|voucher|free\s+(?:delivery|shipping)|compensat|money\s+back|\d+\s*%\s*off|% off|"
    r"chhoot|chhut|paisa\s+wapas|छूट|डिस्काउंट|रिफंड|पैसे\s+वापस|कैशबैक|தள்ளுபடி|ரீஃபண்ட்|பணம்\s+திரும்ப|இலவச)",
    re.I,
)


def promise_violation(outbound: str) -> str | None:
    """Flags any mention of refunds/discounts/free delivery in free-form outbound text
    (LLM output or an ops agent's message). Pre-approved templates bypass this check."""
    m = _PROMISE_OUT.search(outbound or "")
    return m.group(0) if m else None
