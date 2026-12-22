"""Relative date + delivery-slot extraction in English, Hinglish, Hindi and Tamil.

Everything resolves against IST 'today'. Validation (today..+3, not Sunday) happens in
`resolve()`, which also proposes the nearest valid alternative.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from ..clock import open_slots, today_ist, valid_reattempt_dates
from .text import norm

# Order matters: longer / more specific first.
OFFSET_PHRASES: list[tuple[int, list[str]]] = [
    (3, ["in 3 days", "in three days", "after 3 days", "3 days later", "3 din baad", "teen din baad", "3 din bad", "teen din bad",
         "narso", "narson", "तीन दिन बाद", "3 दिन बाद", "नरसों", "மூன்று நாள்", "3 நாள்"]),
    (2, ["day after tomorrow", "day after tmrw", "day after tomorow", "day after tommorow", "overmorrow", "in 2 days", "in two days",
         "after 2 days", "after two days", "2 days later", "parso", "parson", "parsoon", "parsu", "parsho", "parsun", "2 din baad",
         "do din baad", "2 din bad", "do din bad", "परसों", "परसो", "परशों", "दो दिन बाद", "2 दिन बाद", "நாளை மறுநாள்", "நாளைமறுநாள்",
         "நாளை மறு நாள்", "நாளன்னைக்கு", "இரண்டு நாள்", "2 நாள்"]),
    (1, ["tomorrow", "tmrw", "tmr", "tommorow", "tomorow", "tommorrow", "tomarrow", "tmro", "tmrow", "2moro", "2morrow", "next day", "in 1 day", "in one day", "kal", "kl",
         "kall", "agle din", "कल", "நாளை", "நாளைக்கு"]),
    (0, ["today", "tonight", "aaj", "abhi aaj", "आज", "இன்று", "இன்னைக்கு", "இன்றைக்கு", "this evening", "this afternoon"]),
]
OUT_OF_RANGE = ["next week", "next month", "after a week", "after one week", "in a week", "agle hafte", "agle week", "agle mahine",
                "hafte baad", "ek hafte", "अगले हफ्ते", "अगले सप्ताह", "अगले महीने", "एक हफ्ते", "அடுத்த வாரம்", "அடுத்த மாதம்", "ஒரு வாரம்",
                "10 days", "15 days", "after diwali", "after holi"]

WEEKDAYS: list[tuple[int, list[str]]] = [
    (0, ["monday", "mon", "somvar", "somvaar", "सोमवार", "திங்கள்", "திங்கட்கிழமை"]),
    (1, ["tuesday", "tue", "tues", "mangalvar", "mangalwar", "mangalvaar", "मंगलवार", "செவ்வாய்"]),
    (2, ["wednesday", "wed", "budhvar", "budhwar", "budhvaar", "बुधवार", "புதன்"]),
    (3, ["thursday", "thu", "thurs", "guruvar", "guruwar", "brihaspativar", "veervar", "गुरुवार", "बृहस्पतिवार", "வியாழன்"]),
    (4, ["friday", "fri", "shukravar", "shukrawar", "शुक्रवार", "வெள்ளி"]),
    (5, ["saturday", "sat", "shanivar", "shaniwar", "shanivaar", "शनिवार", "சனி"]),
    (6, ["sunday", "sun", "ravivar", "raviwar", "itvaar", "itwar", "itwaar", "रविवार", "इतवार", "ஞாயிறு", "ஞாயிற்றுக்கிழமை"]),
]

SLOTS: list[tuple[str, list[str]]] = [
    ("morning", ["morning", "mrng", "morn", "subah", "subha", "sube", "subeh", "savere", "savera", "early", "सुबह", "सवेरे", "प्रातः", "காலை", "காலையில்", "before noon", "before lunch"]),
    ("afternoon", ["afternoon", "noon", "dopahar", "dopehar", "dupahar", "dophar", "lunch", "दोपहर", "மதியம்", "மத்தியானம்", "பிற்பகல்"]),
    ("evening", ["evening", "eve", "evng", "evening time", "shaam", "sham", "shyam", "night", "raat", "tonight", "after office", "after work", "शाम", "रात", "மாலை", "மாலையில்", "சாயங்காலம்", "இரவு"]),
]
FLEXIBLE = ["any time", "anytime", "kabhi bhi", "koi bhi time", "any slot", "whenever", "कभी भी", "किसी भी समय", "எப்போது வேண்டுமானாலும்", "எந்த நேரமும்"]

@dataclass
class DateSlot:
    offset: int | None = None
    weekday: int | None = None
    explicit: date | None = None
    out_of_range: bool = False
    slot: str | None = None
    flexible: bool = False
    matched: list[str] | None = None

    @property
    def has_date(self) -> bool:
        return self.offset is not None or self.weekday is not None or self.explicit is not None or self.out_of_range

    @property
    def has_any(self) -> bool:
        return self.has_date or self.slot is not None or self.flexible


# ---- typo-tolerant forms (customers type fast on phones) ----
_EXTRA_OFFSET: list[tuple[int, list[str]]] = [
    (2, ["day after", "the day after", "dayafter", "day aftr", "day aftr tomorrow", "day after tom", "after tomorrow", "after tmrw",
         "next to next day", "next to next", "2 days", "two days", "2 din", "do din", "2nd day", "parsu", "parsoo", "परसो"]),
    (3, ["3 days", "three days", "3 din", "teen din"]),
    (1, ["tomm", "tomo", "tomoro", "tomorro", "tomorrw", "tommorw", "tmorrow", "tmorow", "tomarow", "tommarow", "tmw", "tmrrw",
         "2mrw", "2mrow", "2maro", "2mro", "kal ko", "kalko"]),
    (0, ["2day", "tdy", "tday", "aaj hi"]),
]
_EXTRA_WEEKDAY: list[tuple[int, list[str]]] = [
    (0, ["mon", "som"]), (1, ["tue", "tues", "mangal"]), (2, ["wed", "weds", "budh"]), (3, ["thu", "thur", "thurs", "guru"]),
    (4, ["fri", "shukra", "shukr"]), (5, ["sat", "shani"]),
]
_EXTRA_SLOT: list[tuple[str, list[str]]] = [
    ("morning", ["mornin", "morng", "mrning", "mornig", "moring", "first half", "forenoon", "early morning", "before 12", "subhe", "subh"]),
    ("afternoon", ["afternon", "aftrnoon", "afternoonn", "aftn", "after noon", "post lunch", "after lunch", "lunch ke baad", "lunch time",
                   "second half", "2nd half", "dopahar ko", "dupehar"]),
    ("evening", ["evenin", "evning", "evenng", "eveng", "late evening", "after office", "office ke baad", "after work", "office hours ke baad",
                 "sham ko", "shaam ko", "raat ko", "after 6", "after six"]),
]
_MONTHS = {m: i + 1 for i, ms in enumerate([
    ["jan", "january", "जनवरी"], ["feb", "february", "फ़रवरी", "फरवरी"], ["mar", "march", "मार्च"], ["apr", "april", "अप्रैल"],
    ["may", "मई"], ["jun", "june", "जून"], ["jul", "july", "जुलाई"], ["aug", "august", "अगस्त"], ["sep", "sept", "september", "सितंबर"],
    ["oct", "october", "अक्टूबर"], ["nov", "november", "नवंबर"], ["dec", "december", "दिसंबर", "டிசம்பர்"]]) for m in ms}
_MON_RE = "|".join(sorted(map(re.escape, _MONTHS), key=len, reverse=True))
_NUMDATE = re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?\b")
_DATE_PATTERNS = [
    re.compile(r"\b(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m>" + _MON_RE + r")\b"),
    re.compile(r"\b(?P<m>" + _MON_RE + r")\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?\b"),
    re.compile(r"\bnd(?P<d>\d{1,2})m(?P<mm>\d{1,2})\b"),
    re.compile(r"\b(?P<d>\d{1,2})(?:st|nd|rd|th)\b(?!\s+(?:floor|flr|cross|main|stage|block|phase|sector|street|st|lane|road|rd|avenue|"
               r"building|bldg|tower|wing|house|flat|gali|mod|left|right|turn|gate|entrance|apartment|apt|colony|nagar|layout|ward))"),
    re.compile(r"(?:^|\s)(?P<d>\d{1,2})\s*(?:tarikh|tareekh|tarik|तारीख|தேதி)"),
    re.compile(r"\b(?:on|date)\s+(?P<d>\d{1,2})\b(?!\s*(?:am|pm|a m|p m|baje|bje|o clock|oclock|:))"),
]
# a clock time: "5pm", "10 am", "4 baje", "17:00", "at 10", "after 5", "before 12", "2 to 4", "11 ke baad"
_UNIT = r"(?P<u>am|pm|a m|p m|baje|bje|bajey|o clock|oclock|hrs|बजे|மணி)"
_TIME_PATTERNS = [
    re.compile(r"\b(?P<h>\d{1,2})(?:[:.](?P<mi>\d{2}))?\s*" + _UNIT),
    re.compile(r"\b(?P<h>[01]?\d|2[0-3]):(?P<mi>[0-5]\d)\b"),
    re.compile(r"\b(?P<p>at|after|aftr|before|by|around|abt|about|till|until|upto|post|between|from|near|approx)\s+(?P<h>\d{1,2})\b"),
    re.compile(r"(?:^|\s)(?P<h>\d{1,2})\s+(?P<q>ke baad|ke bad|se pehle|se pahle|tak|ke aas paas|ke aaspaas|ke around|ke baad mein|के बाद|से पहले|तक|க்கு மேல்|க்குள்)"),
    re.compile(r"\b(?P<h>\d{1,2})\s*(?:to|se|till|and)\s*\d{1,2}\b"),
]


def _hour_slot(h: int) -> str | None:
    if 6 <= h <= 11:
        return "morning"
    if 12 <= h <= 15:
        return "afternoon"
    if 16 <= h <= 22:
        return "evening"
    return None


def _to24(h: int, unit: str | None) -> int | None:
    unit = (unit or "").replace(" ", "")
    if unit == "am":
        return None if h == 12 or h > 12 else h
    if unit == "pm":
        return 12 if h == 12 else (h + 12 if h < 12 else None)
    if h > 23:
        return None
    # no am/pm: couriers run 9am-8pm, so 1-8 means afternoon/evening
    return h + 12 if 1 <= h <= 8 else h


def _time_slot(m: re.Match) -> str | None:
    g = m.groupdict()
    h = int(g["h"])
    h24 = _to24(h, g.get("u"))
    if h24 is None:
        return None
    before = (g.get("p") in ("before", "by", "till", "until", "upto")) or (g.get("q") or "") in ("se pehle", "se pahle", "tak", "से पहले", "तक", "க்குள்")
    if before:
        h24 -= 1  # "before 12" is the morning run
    return _hour_slot(h24)


def _phrase_spans(t: str, phrase: str) -> list[tuple[int, int]]:
    """Same boundary rules as text.has_any, but every occurrence with its span in `t`."""
    out, padded = [], f" {t} "
    p = phrase.replace("'", "")
    needle = f" {p} " if p.isascii() else f" {p}"
    i = padded.find(needle)
    while i != -1:
        out.append((i, i + len(p)))  # span in t coordinates (padded has a leading space)
        i = padded.find(needle, i + 1)
    return out


_PRE_NEG = {"not", "dont", "never", "na", "nahi"}
_POST_NEG = {"no", "nahi", "nahin", "nhi", "na", "mat", "not", "नहीं", "नही", "मत", "இல்லை", "வேண்டாம்", "busy", "cant", "cannot",
             "wont", "impossible", "mushkil", "difficult"}
_FILLER = {"on", "the", "in", "at", "for", "ko", "come", "deliver", "delivery", "is", "its", "it", "me", "ka", "ki", "ke", "mein", "toh",
           "to", "bhi", "hai", "please", "pls", "plz", "possible", "ok", "okay", "good", "fine", "works", "work", "hoga", "ho", "paega",
           "payega", "sakta", "sakte", "will", "be", "would", "i", "am", "hoon", "hu", "hun", "main", "mai", "but", "par", "lekin"}


@dataclass
class _Mention:
    start: int
    end: int
    kind: str  # date | slot | flex
    value: object
    weak: bool = False  # "tom", "sat", "mon": only a date when a time is also given, or said on its own


# short forms that are also names / words ("Tom", "Sat Nagar", "guru"): trusted only next to a time or alone
_WEAK = {"tom", "mon", "som", "tue", "tues", "mangal", "wed", "weds", "budh", "thu", "thur", "thurs", "guru", "fri", "shukra", "shukr", "sat", "shani"}


def _negated(t: str, m: _Mention, mentions: list[_Mention]) -> bool:
    before = t[: m.start].split()
    after = t[m.end:].split()
    # look back over fillers: "not on tomorrow", "dont come tomorrow"
    j = len(before) - 1
    while j >= 0 and before[j] in ("on", "the", "in", "at", "for", "ko", "come", "deliver", "to", "be"):
        j -= 1
    if j >= 0 and before[j] in ("not", "dont", "never"):
        return True
    # look ahead: "tomorrow no", "kal nahi", "tomorrow is not possible", "நாளை இல்லை"
    k = 0
    while k < len(after) and after[k] in _FILLER:
        k += 1
    if k < len(after) and after[k] in _POST_NEG:
        if after[k] == "not":
            # "evening not morning": the 'not' belongs to the next mention, not to this one
            # (but "tomorrow is not possible, day after" negates tomorrow)
            pos = t.find(" not ", m.end)
            nxt = [x for x in mentions if x.kind == m.kind and x.start > m.end]
            if nxt and pos != -1:
                between = t[pos + 5: nxt[0].start].split()
                if all(w in ("on", "the", "in", "at", "for", "ko", "come", "but") for w in between):
                    return False
        return True
    return False


def _explicit_date(gd: dict, today: date) -> date | None:
    d = int(gd["d"])
    mon = gd.get("m")
    mm = _MONTHS.get(mon) if mon else (int(gd["mm"]) if gd.get("mm") else None)
    if not 1 <= d <= 31 or (mm is not None and not 1 <= mm <= 12):
        return None
    try:
        if mm is None:
            cand = date(today.year, today.month, d)
            if cand < today:  # "the 2nd", said on the 21st -> next month
                nm = today.month % 12 + 1
                cand = date(today.year + (today.month == 12), nm, d)
            return cand
        cand = date(today.year, mm, d)
        if (today - cand).days > 180:  # "5 Jan" said in December
            cand = date(today.year + 1, mm, d)
        return cand
    except ValueError:
        return None


def parse(text: str) -> DateSlot:
    raw = (text or "").lower()
    raw = _NUMDATE.sub(lambda m: f" nd{int(m.group(1))}m{int(m.group(2))} ", raw)  # 22/12, 23-12-2026 survive norm()
    t = norm(raw)
    today = today_ist()
    ds = DateSlot(matched=[])
    mentions: list[_Mention] = []
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    def add(a: int, b: int, kind: str, value: object, label: str) -> None:
        if free(a, b):
            taken.append((a, b))
            mentions.append(_Mention(a, b, kind, value, weak=label in _WEAK))
            ds.matched.append(label)

    # explicit dates first ("22nd dec"), then phrases longest-first so "day after tomorrow" beats "tomorrow"
    for rx in _DATE_PATTERNS:
        for m in rx.finditer(t):
            dt = _explicit_date(m.groupdict(), today)
            if dt is not None:
                add(m.start(), m.end(), "date", ("explicit", dt), m.group(0).strip())
    phrases: list[tuple[str, str, object]] = []
    for off, ph in OFFSET_PHRASES + _EXTRA_OFFSET:
        phrases += [(x, "date", ("offset", off)) for x in ph]
    phrases += [(x, "date", ("oor", None)) for x in OUT_OF_RANGE]
    for wd, ph in WEEKDAYS:
        # 3-letter abbreviations are risky ("sun", "sat", "wed"); the safe short forms live in _EXTRA_WEEKDAY
        phrases += [(x, "date", ("weekday", wd)) for x in ph if len(x) > 3 or not x.isascii()]
    for wd, ph in _EXTRA_WEEKDAY:
        phrases += [(x, "date", ("weekday", wd)) for x in ph]
    phrases.append(("tom", "date", ("offset", 1)))
    for sl, ph in SLOTS + _EXTRA_SLOT:
        phrases += [(x, "slot", sl) for x in ph]
    phrases += [(x, "flex", True) for x in FLEXIBLE]
    phrases.sort(key=lambda x: len(x[0]), reverse=True)
    for ph, kind, val in phrases:
        for a, b in _phrase_spans(t, ph):
            add(a, b, kind, val, ph)
    for rx in _TIME_PATTERNS:
        for m in rx.finditer(t):
            sl = _time_slot(m)
            if sl:
                add(m.start(), m.end(), "slot", sl, m.group(0).strip())
    # a bare small number right after a day word: "kal 5", "tomorrow 10"
    for mn in [x for x in mentions if x.kind == "date"]:
        m = re.match(r"\s+(\d{1,2})\b(?!\s*(?:st|nd|rd|th|" + _MON_RE + "))", t[mn.end:])
        if m and not any(x.kind == "slot" for x in mentions):
            sl = _hour_slot(_to24(int(m.group(1)), None) or -1)
            if sl:
                add(mn.end + m.start(1), mn.end + m.end(1), "slot", sl, m.group(1))

    mentions.sort(key=lambda x: x.start)
    has_time = any(m.kind == "slot" for m in mentions)
    alone = len([w for w in t.split() if w not in _FILLER]) <= 1
    mentions = [m for m in mentions if not m.weak or has_time or alone]
    live = [m for m in mentions if not _negated(t, m, mentions)]
    dates_ = [m for m in live if m.kind == "date"]
    slots_ = [m for m in live if m.kind == "slot"]
    if dates_:
        kind, val = dates_[-1].value  # the last thing they said wins: "tomorrow... no, day after"
        if kind == "offset":
            ds.offset = val
        elif kind == "weekday":
            ds.weekday = val
        elif kind == "explicit":
            ds.offset = (val - today).days
        else:
            ds.out_of_range = True
    if slots_:
        ds.slot = slots_[-1].value
    elif any(m.kind == "flex" for m in live):
        ds.flexible = True
    return ds


@dataclass
class Resolution:
    date: date | None
    ok: bool
    problem: str | None = None  # sunday | out_of_range | past | missing | today_closed
    suggestion: date | None = None


def resolve(ds: DateSlot, today: date | None = None) -> Resolution:
    today = today or today_ist()
    valid = valid_reattempt_dates()
    if ds.out_of_range:
        return Resolution(None, False, "out_of_range", valid[-1] if valid else None)
    target: date | None = None
    if ds.offset is not None:
        target = today + timedelta(days=ds.offset)
    elif ds.weekday is not None:
        delta = (ds.weekday - today.weekday()) % 7
        target = today + timedelta(days=delta)
    elif ds.explicit is not None:
        target = ds.explicit
    if target is None:
        return Resolution(None, False, "missing")
    if target < today:
        return Resolution(None, False, "past", valid[0] if valid else None)
    if target.weekday() == 6:
        nxt = [d for d in valid if d > target] or valid
        return Resolution(target, False, "sunday", nxt[0] if nxt else None)
    if target > today + timedelta(days=3):
        return Resolution(target, False, "out_of_range", valid[-1] if valid else None)
    if target == today_ist() and not open_slots(target):
        return Resolution(target, False, "today_closed", valid[0] if valid else None)
    return Resolution(target, True)
