from __future__ import annotations

from datetime import date

from ..clock import today_ist, valid_reattempt_dates
from .templates import GREET, LANDMARK_FMT, MONTH, RELDAY, REMARK, SLOT, WEEKDAY, T


class _Safe(dict):
    def __missing__(self, key):  # never crash on a missing variable
        return ""


def fmt_date(d: date, lang: str) -> str:
    lang = lang if lang in WEEKDAY else "en"
    base = f"{WEEKDAY[lang][d.weekday()]}, {d.day} {MONTH[lang][d.month - 1]}"
    rel = RELDAY[lang].get((d - today_ist()).days)
    return f"{base} ({rel})" if rel else base


def fmt_slot(slot: str | None, lang: str) -> str:
    lang = lang if lang in SLOT else "en"
    return SLOT[lang].get(slot or "", slot or "")


def remark_text(remark: str | None, lang: str) -> str:
    return REMARK.get(remark or "", REMARK["_default"]).get(lang, REMARK["_default"]["en"])


def landmark_text(landmark: str | None, lang: str) -> str:
    return LANDMARK_FMT.get(lang, LANDMARK_FMT["en"]).format(landmark=landmark) if landmark else ""


def render(key: str, lang: str, **vars) -> str:
    lang = lang if lang in T else "en"
    tpl = T[lang].get(key) or T["en"].get(key) or key
    if "days" not in vars:  # only offer days we can actually still deliver on (no "today" at 9pm, no Sunday)
        vars["days"] = day_options(lang)
    if "maxdate" not in vars:
        vd = valid_reattempt_dates()
        vars["maxdate"] = fmt_date(vd[-1], lang) if vd else ""
    return tpl.format_map(_Safe(vars))


def greet(lang: str, tone: str, name: str, brand: str) -> str:
    lang = lang if lang in GREET else "en"
    tone = tone if tone in ("friendly", "formal") else "friendly"
    first = (name or "").split()[0] if name else ""
    return GREET[lang][tone].format(name=first, brand=brand)


def day_options(lang: str) -> str:
    from .templates import DAYS_SHORT, WEEKDAY

    lang = lang if lang in DAYS_SHORT else "en"
    t = today_ist()
    out = []
    for d in valid_reattempt_dates()[:3]:
        off = (d - t).days
        out.append(DAYS_SHORT[lang][off] if off in DAYS_SHORT[lang] else WEEKDAY[lang][d.weekday()])
    return " / ".join(out)
