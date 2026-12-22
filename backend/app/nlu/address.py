"""Local (never sent to an LLM) address extraction: line1, landmark, pincode.

Handles the four languages' landmark markers ("near X", "X ke paas", "X के पास", "X அருகில்")
and flags malformed pincodes (5 or 7 digits) so the agent asks again instead of writing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .text import norm

PIN_WORDS = r"(?:pin\s*code|pincode|pin|zip|postal\s*code|पिनकोड|पिन\s*कोड|पिन|பின்கோடு|பின்\s*கோடு|அஞ்சல்\s*குறியீடு)"
_PIN_KW = re.compile(PIN_WORDS + r"\s*(?:is|hai|है|:|-|=|number|no\.?)?\s*(\d[\d\s]{3,8}\d)", re.I)
_NUM = re.compile(r"(?<![\d])(\d{4,7})(?![\d])")
_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")

LANDMARK_BEFORE = [  # marker precedes the landmark
    r"\b(?:near(?:\s+to)?|nr\.?|opposite(?:\s+to)?|opp\.?|behind|next\s+to|beside|in\s+front\s+of|close\s+to|landmark(?:\s+is)?\s*:?|लैंडमार्क|landmark\s+hai)\s+(?P<lm>[^,.\n।]+)",
]
LANDMARK_AFTER = [  # marker follows the landmark
    r"(?P<lm>[^,.\n।]+?)\s+(?:ke|kay|k)\s+(?:paas|pass|pas|saamne|samne|peeche|piche|bagal\s+mein|bagal\s+me|nazdeek|najdik)\b",
    r"(?P<lm>[^,.\n।]+?)\s+के\s+(?:पास|सामने|पीछे|बगल\s+में|नज़दीक|नजदीक)",
    r"(?P<lm>[^,.\n।]+?)\s+(?:அருகில்|அருகே|பக்கத்தில்|எதிரில்|எதிரே|பின்னால்|அருகாமையில்)",
]
LEAD_INS = [
    r"^.*?\b(?:address\s+is\s+wrong|wrong\s+address|address\s+galat\s+hai|address\s+galat|address\s+sahi\s+nahi|incorrect\s+address|address\s+is\s+incorrect)\b[^.:\n]*[.:\n]?",
    r"^.*?(?:पता\s+गलत\s+है|पता\s+ग़लत\s+है|गलत\s+पता)[।.:]?",
    r"^.*?(?:முகவரி\s+தவறு|தவறான\s+முகவரி)[.:]?",
    r"^\s*(?:it\s+is|it's|its|correct\s+address\s+is|new\s+address\s+is|new\s+address|my\s+address\s+is|address\s+is|address|sahi\s+address|sahi\s+address\s+hai|naya\s+address|नया\s+पता|सही\s+पता|பதிய\s+முகவரி|சரியான\s+முகவரி)\s*[:\-]?\s*",
]
HOUSE_HINT = re.compile(r"(?:\b(?:flat|house|h\.?\s*no|plot|door|shop|block|building|bldg|apt|apartment|tower|floor|room|gali|lane|street|road|sector|phase|nagar|colony|society|cross|main|layout|extension|enclave|marg)\b|\d+\s*[/-]?\s*[a-z]?\b|[a-z]-\d+|मकान|फ्लैट|गली|कॉलोनी|नगर|வீடு|தெரு|நகர்)", re.I)


@dataclass
class AddressParse:
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    bad_pincode: str | None = None  # looked like a pincode but wasn't 6 digits
    city: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def has_any(self) -> bool:
        return bool(self.line1 or self.landmark or self.pincode or self.bad_pincode)


def _clean(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip(" ,.-:;।")
    return s


def extract_pincode(text: str) -> tuple[str | None, str | None]:
    """(good_pin, bad_pin). Prefers numbers right after a 'pincode' keyword; ignores phone numbers."""
    t = _PHONE.sub(" ", text)
    m = _PIN_KW.search(t)
    cands: list[str] = []
    if m:
        cands.append(re.sub(r"\s", "", m.group(1)))
    else:
        nums = _NUM.findall(t)
        # a bare number is only a pincode candidate if it is 5-7 digits and the message is short or it's the last number
        if nums:
            cands.append(nums[-1])
    for c in cands:
        if re.fullmatch(r"[1-9]\d{5}", c):
            return c, None
        if 4 <= len(c) <= 7:
            return None, c
    return None, None


def parse(text: str, known_city: str | None = None) -> AddressParse:
    ap = AddressParse()
    raw = text.strip()
    ap.pincode, ap.bad_pincode = extract_pincode(raw)

    body = raw
    for pat in LEAD_INS:
        body = re.sub(pat, "", body, count=1, flags=re.I | re.S).strip()
    # drop leading chatter sentences that carry no number ("Ghar ka number missing tha.", "Full address:")
    parts = re.split(r"(?<=[.।:])\s+", body)
    while len(parts) > 1 and not re.search(r"\d", parts[0]):
        parts.pop(0)
    body = " ".join(parts).strip()
    for pat in LEAD_INS[-1:]:
        body = re.sub(pat, "", body, count=1, flags=re.I | re.S).strip()

    # landmark
    lm_span = None
    for pat in LANDMARK_BEFORE + LANDMARK_AFTER:
        m = re.search(pat, body, flags=re.I)
        if m:
            lm = _clean(m.group("lm"))
            lm = re.sub(r"^(?:the|a)\s+", "", lm, flags=re.I)
            lm = re.split(r"\s*(?:" + PIN_WORDS + r")\b", lm, flags=re.I)[0]
            lm = _clean(lm)
            if lm and not re.fullmatch(r"\d+", lm):
                ap.landmark = lm
                lm_span = m.span()
            break

    # line1 = remaining comma segments that are not landmark / pincode / city
    segs = [s for s in re.split(r"[,\n।]", body) if s.strip()]
    keep: list[str] = []
    for s in segs:
        st = _clean(s)
        if not st:
            continue
        if ap.landmark and ap.landmark.lower() in st.lower():
            continue
        if re.search(PIN_WORDS, st, flags=re.I) or re.fullmatch(r"\d{4,7}", st):
            continue
        if known_city and st.lower() == known_city.lower():
            ap.city = known_city
            continue
        if re.search(r"\b(?:sorry|correct|yes|haan|please|pls|thanks|thank you)\b", st, flags=re.I) and not HOUSE_HINT.search(st):
            continue
        keep.append(st)
    line1 = _clean(", ".join(keep))
    # strip trailing bits like "and" or a trailing pin we already captured
    if ap.pincode:
        line1 = _clean(line1.replace(ap.pincode, ""))
    if line1 and HOUSE_HINT.search(line1) and len(line1) >= 4:
        ap.line1 = line1
    _ = lm_span
    return ap


def looks_like_address(text: str) -> bool:
    t = norm(text)
    if extract_pincode(text) != (None, None):
        return True
    return bool(re.search(r"\b(?:address|flat|house|plot|sector|landmark|near|colony|nagar|lane|street|road|gali|pata|पता|मकान|முகவரி|பின்கோடு|அருகில்)\b", t)) or "के पास" in t or "अरुகில்" in t
