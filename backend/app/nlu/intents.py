"""Rule tier of the NLU: turns one customer message into a structured NLUResult.

Precedence is deliberate: opt-out > promise ask > concrete slots (date/address/prepaid) >
cancel/RTO > abuse > yes/no > off-topic. Negation is handled for the dangerous cases
("don't cancel", "cancel mat karo", "நான் ரத்து செய்ய வேண்டாம்") so a reluctant 'no' is never
turned into an RTO.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from . import address as addr_mod
from . import dates as dates_mod
from . import lang as lang_mod
from . import safety
from .text import has_any, norm

AFFIRM = ["y", "yes", "yeah", "yea", "yess", "yes please", "s", "k", "kk", "yep", "yup", "ya", "yes correct", "correct", "right", "ok", "okay", "okk", "ok done", "sure", "confirm",
          "confirmed", "fine", "perfect", "done", "go ahead", "proceed", "that's right", "thats right", "absolutely", "please do",
          "haan", "han", "haa", "ha", "haanji", "haan ji", "ji haan", "ji", "sahi", "sahi hai", "theek", "theek hai", "thik hai",
          "thik", "bilkul", "kar do", "kardo", "krdo", "accha", "acha", "chalega", "ho jayega", "pakka",
          "हाँ", "हां", "हा", "जी", "जी हाँ", "सही", "सही है", "ठीक", "ठीक है", "बिल्कुल", "हाँ जी", "कर दो", "चलेगा", "पक्का",
          "ஆம்", "ஆமாம்", "சரி", "ஓகே", "சரியானது", "சரிதான்", "செய்யுங்கள்", "ம்ம்", "உறுதி",
          # how people actually type a yes on a phone
          "hn", "hnn", "hnji", "hanji", "haa ji", "ha ji", "haan haan", "han ji", "hmm", "hm", "hmmm", "hmm ok", "yes ji", "ok ji", "okay ji",
          "yes sir", "yes madam", "yes maam", "theek h", "thik h", "sahi h", "shi hai", "sai hai", "sahi hai ji", "haan sahi", "ha sahi",
          "yea", "yah", "yaa", "yas", "yesss", "okey", "okie", "oki", "okkk", "alright", "all right", "cool", "good", "great", "yes yes",
          "bilkul sahi", "ekdum sahi", "हम्म", "हाँजी", "हांजी", "जी हां", "हाँ हाँ", "ஆமா", "சரி சரி", "ஆமாங்க", "சரிங்க",
          "\U0001f44d", "\u2705", "\U0001f44c"]
DENY = ["no", "nope", "nah", "not correct", "incorrect", "wrong", "not right", "change", "change it", "galat", "galat hai",
        "nahi", "nahin", "nai", "na", "mat", "nhi", "sahi nahi", "theek nahi",
        "नहीं", "नही", "ना", "गलत", "ग़लत", "सही नहीं", "இல்லை", "தவறு", "வேண்டாம் மாற்று", "மாற்றவும்", "சரியில்லை",
        "nai", "naa", "nhi", "ni", "no no", "nahi nahi", "nahi ji", "no sir", "galat h", "not ok", "no thats wrong", "இல்லைங்க", "\u274c", "\U0001f44e"]

RTO = ["never ordered", "not ordered", "didn't order", "didnt order", "did not order", "haven't ordered", "havent ordered",
       "i didnt place", "i didn't place", "not my order", "wrong order", "cancel", "cancel it", "cancel the order", "don't want",
       "dont want", "do not want", "no longer want", "not interested", "don't need", "dont need", "return it", "send it back",
       "take it back", "return to sender", "refuse", "refused", "reject",
       "order nahi kiya", "order hi nahi kiya", "maine order nahi", "maine nahi mangaya", "nahi mangaya", "nahi chahiye",
       "nai chahiye", "nhi chahiye", "nahi chaiye", "mat bhejo", "wapas le jao", "wapas bhej do", "wapis le jao", "cancel karo",
       "cancel kar do", "cancel kardo", "radd karo", "nahi lena", "nahi lunga", "nahi lungi",
       "ऑर्डर नहीं किया", "आर्डर नहीं किया", "मैंने ऑर्डर नहीं", "नहीं मंगाया", "नहीं चाहिए", "वापस ले जाइए", "वापस ले जाओ",
       "वापस भेज दो", "रद्द", "कैंसल", "नहीं लेना", "नहीं लूंगा", "नहीं लूँगा",
       "ஆர்டர் செய்யவில்லை", "ஆர்டர் பண்ணல", "நான் ஆர்டர் செய்யவில்லை", "ரத்து", "வேண்டாம்", "திருப்பி அனுப்பு", "திருப்பி அனுப்புங்கள்",
       "கேன்சல்", "எடுத்துச் செல்லுங்கள்"]
STRONG_RTO = ["never ordered", "not ordered", "didnt order", "did not order", "havent ordered", "i didnt place", "not my order",
              "order nahi kiya", "order hi nahi kiya", "maine order nahi", "nahi mangaya", "ऑर्डर नहीं किया", "आर्डर नहीं किया",
              "मैंने ऑर्डर नहीं", "नहीं मंगाया", "ஆர்டர் செய்யவில்லை", "ஆர்டர் பண்ணல", "return it", "send it back", "wapas le jao",
              "वापस ले जाइए", "திருப்பி அனுப்பு"]
NEG_RTO = ["don't cancel", "dont cancel", "do not cancel", "no cancel", "not cancel", "cancel mat", "cancel nahi", "cancel na",
           "mat cancel", "radd mat", "रद्द मत", "कैंसल मत", "रद्द न", "ரத்து செய்ய வேண்டாம்", "ரத்து செய்யாதீர்கள்", "கேன்சல் வேண்டாம்",
           "don't return", "dont return", "do not return", "wapas mat", "वापस मत", "திருப்பி அனுப்ப வேண்டாம்"]
WANT = ["i want it", "i want the order", "still want", "i need it", "want it", "need it", "please deliver", "deliver it",
        "deliver again", "send again", "come again", "chahiye", "chaiye", "haan chahiye", "bhej do", "bhejo", "le lunga", "le lungi",
        "aa jao", "aa jaiye", "de do", "deliver karo", "चाहिए", "भेज दो", "भेजो", "आ जाइए", "आ जाओ", "ले लूंगा", "ले लूँगा",
        "வேண்டும்", "அனுப்புங்கள்", "கொண்டு வாருங்கள்", "வாருங்கள்", "டெலிவரி செய்யுங்கள்"]
PREPAID = ["online", "pay online", "upi", "gpay", "google pay", "phonepe", "phone pe", "paytm", "payment link", "pay link",
           "link bhej", "link send", "send link", "send me a link", "send a link", "card", "net banking", "netbanking", "prepaid",
           "pay now", "pay by", "qr", "scan", "ऑनलाइन", "यूपीआई", "लिंक", "भुगतान", "पेमेंट", "ஆன்லைன்", "யுபிஐ", "லிங்க்", "இணைப்பு", "செலுத்த"]
CASH_LATER = ["cash ready", "cash rakhunga", "paise ready", "paisa ready", "cash will be ready", "will keep cash", "keep cash ready"]
OFFTOPIC = ["match", "cricket", "score", "movie", "weather", "recommend", "joke", "news", "election", "ipl", "song", "who won",
            "kaun jeeta", "मैच", "क्रिकेट", "स्कोर", "फिल्म", "मौसम", "மேட்ச்", "கிரிக்கெட்", "ஸ்கோர்", "படம்", "வானிலை",
            "ஜெயித்தார்", "recipe", "girlfriend", "boyfriend", "bitcoin", "stock", "phone suggest", "which phone", "good phone",
            "jeeta", "जीता", "phone batao", "accha phone", "achha phone", "acha phone", "smartphone", "laptop", "batao kaun",
            "फोन बताओ", "போன் சொல்லுங்கள்", "நல்ல போன்"]
HUMAN = ["talk to human", "talk to a human", "real person", "agent", "customer care", "call me", "manager", "speak to someone",
         "insaan se baat", "kisi se baat", "call karo", "phone karo", "बात कराओ", "कॉल करो", "फोन करो", "மனிதரிடம்", "அழையுங்கள்", "கால் பண்ணுங்க"]
SAME_ADDRESS = ["same address", "same as before", "address is correct", "address is right", "address was correct", "address was right",
                "correct address only", "my address is correct", "address is fine", "nothing wrong with the address", "address is same",
                "address same", "same hi hai", "wahi address", "vahi address", "vhi address", "whi address", "wohi address", "wohi hai address",
                "yahi address", "yehi address", "address sahi hai", "address sahi tha", "address sahi h", "address theek hai", "address thik hai",
                "address thik h", "address toh sahi", "address to sahi", "pata sahi hai", "pata wahi hai", "pata vahi hai", "address wahi hai",
                "address vahi hai", "address vhi hai", "purana address", "old address", "address change nahi", "no change in address",
                "पता सही है", "वही पता", "पता वही है", "वही एड्रेस", "एड्रेस सही है", "पता ठीक है", "முகவரி சரி", "அதே முகவரி",
                "முகவரி சரியானது", "முகவரி சரிதான்", "முகவரியில் தவறு இல்லை"]
DONT_KNOW = ["dont know", "do not know", "not sure", "no idea", "dunno", "idk", "dont remember", "do not remember", "cant remember",
             "can not remember", "forgot", "forgotten", "dont recall", "pata nahi", "pata nhi", "pta nahi", "pta nhi", "nahi pata", "nhi pata",
             "malum nahi", "maloom nahi", "malum nhi", "yaad nahi", "yaad nhi", "yad nahi", "yad nhi", "yaad nai", "bhool gaya", "bhool gayi",
             "bhul gaya", "bhul gayi", "aap dekh lo", "aap check kar lo", "you check", "please check", "check kar lo", "khud dekh lo",
             "पता नहीं", "मालूम नहीं", "याद नहीं", "भूल गया", "भूल गई", "आप देख लो", "தெரியாது", "நினைவில்லை", "ஞாபகம் இல்லை",
             "மறந்துவிட்டேன்", "மறந்துட்டேன்", "நீங்களே பாருங்கள்"]
COURIER_FAULT = ["didnt call", "did not call", "didnt come", "did not come", "never came", "nobody came", "no one came", "noone came", "courier didnt come", "courier never came", "courier did not come",
                 "didnt get any call", "did not get any call", "no call", "never called", "nobody called", "no one called", "i was home",
                 "i was at home", "koi nahi aaya", "koi aaya hi nahi", "koi nhi aaya", "call nahi aaya", "call nhi aaya", "call nahi kiya",
                 "phone nahi aaya", "phone nahi kiya", "main ghar par tha", "main ghar pe tha", "main ghar pe thi", "ghar par hi tha",
                 "कोई नहीं आया", "कॉल नहीं आया", "फोन नहीं आया", "मैं घर पर था", "मैं घर पर थी", "யாரும் வரவில்லை", "அழைப்பு வரவில்லை",
                 "போன் வரவில்லை", "நான் வீட்டில் தான் இருந்தேன்"]
ADDRESS_WORDS = ["address", "pata", "pin code", "pincode", "landmark", "पता", "पिनकोड", "முகவரி", "பின்கோடு"]


_W = r"[^\s.,!?।;:]+"  # one word, never crossing a sentence break
_PREPAID_NEG = re.compile(
    r"(?:\b(?:no|not|don'?t|dont|do not|can'?t|cannot|won'?t|never|nahi|nahin|nhi|mat)\b(?:\s+" + _W + r"){0,3}\s+(?:online|upi|link|card|gpay|paytm|prepaid)\b)"
    r"|(?:\b(?:online|upi|link|card|prepaid)\b(?:\s+" + _W + r"){0,2}\s+(?:nahi|nahin|nhi|mat|not)\b)"
    r"|(?:ऑनलाइन(?:\s+" + _W + r"){0,2}\s+नहीं)|(?:ஆன்லைன்(?:\s+" + _W + r"){0,2}\s+(?:வேண்டாம்|இல்லை|முடியாது))",
    re.I,
)


@dataclass
class NLUResult:
    lang: str = "en"
    lang_conf: float = 0.0
    opt_out: bool = False
    abuse: str | None = None
    promise_ask: str | None = None
    affirm: bool = False
    deny: bool = False
    rto: bool = False
    want: bool = False
    prepaid: bool = False
    offtopic: bool = False
    human: bool = False
    same_address: bool = False  # "address was right", "vhi address tha"
    dont_know: bool = False  # "yaad nahi", "not sure", "pata nahi"
    courier_fault: bool = False  # "nobody came", "call nahi aaya"
    day_offset: int | None = None
    weekday: int | None = None
    out_of_range: bool = False
    slot: str | None = None
    flexible_slot: bool = False
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    bad_pincode: str | None = None
    city: str | None = None  # the city on file, when the customer repeated it
    address_mentioned: bool = False
    intent: str = "unknown"  # primary intent label
    tier: str = "rules"
    confidence: float = 0.0
    matched: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def has_date_or_slot(self) -> bool:
        return self.day_offset is not None or self.weekday is not None or self.out_of_range or self.slot is not None or self.flexible_slot

    @property
    def has_address(self) -> bool:
        return bool(self.line1 or self.landmark or self.pincode or self.bad_pincode)


def _short_reply(t: str, phrases: list[str]) -> bool:
    """yes/no style answers: the whole message (<= 5 words) is made of the phrase plus fillers."""
    if len(t.split()) > 6:
        return False
    return has_any(t, phrases) is not None


def analyse(text: str, *, prev_lang: str | None = None, expect_address: bool = False, known_city: str | None = None) -> NLUResult:
    r = NLUResult()
    t = norm(text)
    r.lang, r.lang_conf = lang_mod.detect(text, prev_lang)
    r.opt_out = safety.is_opt_out(text)
    r.promise_ask = safety.asks_for_promise(text)
    r.abuse = safety.is_abusive(text)
    r.human = has_any(t, HUMAN) is not None

    ds = dates_mod.parse(text)
    r.day_offset, r.weekday, r.out_of_range, r.slot, r.flexible_slot = ds.offset, ds.weekday, ds.out_of_range, ds.slot, ds.flexible
    r.matched += ds.matched or []

    r.address_mentioned = expect_address or has_any(t, ADDRESS_WORDS) is not None or addr_mod.looks_like_address(text)
    if r.address_mentioned:
        ap = addr_mod.parse(text, known_city)
        # only trust a bare number as a pincode when we are actually talking about addresses
        r.line1, r.landmark, r.pincode, r.bad_pincode, r.city = ap.line1, ap.landmark, ap.pincode, ap.bad_pincode, ap.city
        if not (expect_address or has_any(t, ADDRESS_WORDS)) and not (ap.line1 or ap.landmark):
            r.pincode = r.bad_pincode = None

    neg_rto = has_any(t, NEG_RTO) is not None
    rto_hit = has_any(t, RTO)
    # "வேண்டாம்" (don't want) vs "வேண்டும்" (want) and "nahi chahiye" vs "haan chahiye" are handled by the lexicons
    r.rto = bool(rto_hit) and not neg_rto
    if r.rto and re.search(r"\b(?:dont|do not|no longer) want to\b", t) and not has_any(t, STRONG_RTO):
        r.rto = False  # "don't want to pay online" is about the payment, not the order
    if r.rto and r.has_date_or_slot and not has_any(t, STRONG_RTO):
        # a weak "cancel / don't want" next to a concrete delivery time means: not like that, like this
        r.rto, r.want = False, True
    r.want = has_any(t, WANT) is not None or neg_rto
    if r.want and rto_hit and not neg_rto and has_any(t, ["nahi chahiye", "nai chahiye", "nhi chahiye", "नहीं चाहिए", "வேண்டாம்", "don't want", "dont want", "do not want"]):
        r.want = False
    r.prepaid = has_any(t, PREPAID) is not None and not _PREPAID_NEG.search((text or "").lower().replace("’", "'"))
    if has_any(t, CASH_LATER):
        r.prepaid = False
    r.offtopic = has_any(t, OFFTOPIC) is not None
    r.dont_know = has_any(t, DONT_KNOW) is not None
    r.same_address = has_any(t, SAME_ADDRESS) is not None and not re.search(
        r"\b(?:galat|wrong|incorrect|not correct|nahi hai sahi|sahi nahi|theek nahi)\b|गलत|தவறு", t)
    r.courier_fault = has_any(t, COURIER_FAULT) is not None
    if r.dont_know:  # "pata nahi" is not an address and not an RTO "nahi"
        r.address_mentioned = expect_address
        if not expect_address:
            r.line1 = r.landmark = r.pincode = r.bad_pincode = None
        r.rto = False
    r.affirm = _short_reply(t, AFFIRM) and not has_any(t, ["not correct", "sahi nahi", "theek nahi", "सही नहीं", "சரியில்லை"])
    if not r.affirm and re.fullmatch(r"(?:h+a*n+|h+m+|ha+n*|j+i+|y+e+s+|y+a+|o+k+(?:a+y+)?|k+)(?:\s+(?:ji|sir|maam|madam|bhai|hai|h))?", t):
        r.affirm = True
    r.deny = _short_reply(t, DENY) and not r.affirm
    if r.affirm and has_any(t, ["no", "nahi", "नहीं", "இல்லை", "galat", "गलत", "தவறு", "wrong"]) and not has_any(t, ["no problem", "koi baat nahi"]):
        # "yes... no wait" -> treat as not a clean yes
        r.affirm = False
        r.deny = True

    # ---- primary intent (precedence) ----
    if r.opt_out:
        r.intent, r.confidence = "opt_out", 1.0
    elif r.promise_ask and not (r.has_date_or_slot and not r.rto):
        r.intent, r.confidence = "promise_ask", 0.95
    elif r.prepaid and not r.rto:
        r.intent, r.confidence = "prepaid", 0.9
    elif r.courier_fault and not r.has_date_or_slot and not r.has_address and not r.rto:
        r.intent, r.confidence = "courier_fault", 0.85
    elif r.same_address and not r.has_date_or_slot:
        r.intent, r.confidence = "same_address", 0.9
    elif r.dont_know and not r.has_date_or_slot and not (r.pincode or r.line1):
        r.intent, r.confidence = "dont_know", 0.85
    elif r.has_address and (expect_address or r.line1 or r.landmark or r.pincode or r.bad_pincode):
        r.intent, r.confidence = "address", 0.9
    elif r.offtopic and r.slot is None and not r.rto and not r.want:
        r.intent, r.confidence = "offtopic", 0.85
    elif r.has_date_or_slot and not (r.rto and not r.want):
        r.intent, r.confidence = "reattempt", 0.9
    elif r.rto:
        r.intent, r.confidence = "rto", 0.9
    elif r.abuse:
        r.intent, r.confidence = "abuse", 0.95
    elif r.human:
        r.intent, r.confidence = "human", 0.9
    elif r.affirm:
        r.intent, r.confidence = "affirm", 0.9
    elif r.deny:
        r.intent, r.confidence = "deny", 0.85
    elif r.want:
        r.intent, r.confidence = "want", 0.8
    elif r.offtopic:
        r.intent, r.confidence = "offtopic", 0.85
    else:
        r.intent, r.confidence = "unknown", 0.0
    # mixed signals lower confidence so higher tiers can double-check
    if r.intent in ("reattempt", "rto") and r.rto and r.want:
        r.confidence = 0.55
    if re.search(r"\?\s*$", text or "") and r.intent == "unknown":
        r.offtopic = True
    return r
