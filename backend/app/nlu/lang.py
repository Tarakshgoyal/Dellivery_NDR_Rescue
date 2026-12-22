"""Language detection for en / hi (Devanagari) / hinglish (Roman Hindi) / ta (Tamil script)."""
from __future__ import annotations

import re

from .text import norm

DEVANAGARI = re.compile(r"[\u0900-\u097F]")
TAMIL = re.compile(r"[\u0B80-\u0BFF]")
LATIN = re.compile(r"[a-zA-Z]")

# Common Roman-Hindi function words / delivery vocabulary
HINGLISH = {
    "hai", "hain", "tha", "thi", "nahi", "nahin", "nai", "haan", "han", "ha", "ji", "kal", "parso", "parson", "parsoon",
    "aaj", "subah", "sube", "shaam", "sham", "dopahar", "dopehar", "raat", "mujhe", "mera", "meri", "mere", "main", "mai",
    "hum", "aap", "tum", "kya", "kyun", "kyu", "kab", "kaise", "karo", "kar", "karna", "karta", "karti", "dena",
    "bhej", "bhejo", "bhai", "bhaiya", "galat", "sahi", "theek", "thik", "accha", "acha", "chahiye", "chaiye", "wapas",
    "lelo", "jao", "jaiye", "aana", "aao", "aaiye", "ghar", "pe", "par", "ke", "ki", "ka", "ko", "se", "paas",
    "pass", "saamne", "peeche", "mat", "abhi", "baad", "din", "baje", "paisa", "paise", "nakad", "lunga", "lungi",
    "dimaag", "pagal", "bekaar", "bakwas", "kaun", "jeeta", "baar", "hoon", "hu", "hoga", "hogi", "sakta", "sakti",
    "bilkul", "zaroor", "phir", "pehle", "toh", "bhi", "wala", "wali", "liya", "kiya", "diya", "raha", "rahi",
    "khao", "bhejna", "band", "matlab", "gaya", "gayi", "chuka", "nhi", "kr", "krdo", "kardo", "bata", "batao",
    "hnn", "hnji", "haanji", "hanji", "haa", "krna", "krungi", "krunga", "dedo",
    "bhejdo", "bhejiye", "dijiye", "kijiye", "chalega", "chalo", "achha", "aur", "lekin", "jab",
    "wahi", "vahi", "vhi", "yahi", "yaad", "pata", "maine", "humne", "apna", "apni", "kuch", "koi", "sab",
}
# Roman-Hindi verb endings: karungi, dunga, bhejenge, karegi, dijiye, karwa ... (with English look-alikes excluded)
HI_MORPH = re.compile(r"^[a-z]{1,}(?:ungi|unga|ungaa|oongi|oonga|enge|engi|egi|ega|oge|ogi|iye|ijiye|wana|wani|wado|wao|unga)$")
NOT_HI = {"challenge", "revenge", "avenge", "scavenge", "omega", "vega", "mega", "bodega", "lunge", "plunge", "single"}
ENGLISH = {
    "the", "is", "am", "are", "was", "i", "you", "it", "please", "yes", "no", "deliver", "delivery", "tomorrow",
    "today", "morning", "evening", "afternoon", "address", "wrong", "correct", "near", "pay", "online", "cash",
    "order", "ordered", "never", "cancel", "want", "dont", "don't", "not", "my", "me", "can", "will", "what", "who",
    "send", "link", "time", "day", "after", "this", "that", "of", "and", "in", "on", "at", "for", "with", "stop",
    "people", "useless", "wasting", "give", "discount", "refund", "accept", "recommend", "good", "phone", "score",
}

# English words that Hinglish speakers use all the time: weak evidence of English
LOANWORDS = {"order", "cancel", "online", "pay", "cash", "link", "send", "delivery", "deliver", "address", "time", "phone",
             "ok", "please", "near", "after", "morning", "evening", "afternoon", "today", "tomorrow", "correct", "wrong"}

SUPPORTED = ("en", "hi", "hinglish", "ta")


def detect(text: str, fallback: str | None = None) -> tuple[str, float]:
    """Returns (lang, confidence). Short/ambiguous Latin text (e.g. 'STOP', 'ok') -> fallback."""
    if not text or not text.strip():
        return (fallback or "en", 0.0)
    dev = len(DEVANAGARI.findall(text))
    tam = len(TAMIL.findall(text))
    lat = len(LATIN.findall(text))
    if tam and tam >= dev:
        return ("ta", min(1.0, 0.6 + tam / max(1, tam + lat)))
    if dev:
        return ("hi", min(1.0, 0.6 + dev / max(1, dev + lat)))
    toks = norm(text).split()
    if not toks:
        return (fallback or "en", 0.0)
    hi_score = sum(1 for w in toks if w in HINGLISH or (w not in NOT_HI and w not in ENGLISH and HI_MORPH.match(w)))
    en_score = sum((0.5 if w in LOANWORDS else 1.0) for w in toks if w in ENGLISH)
    if hi_score == 0 and en_score == 0:
        return (fallback or "en", 0.2)
    # a tie goes to Hinglish: English loanwords (link, online, order) are normal in Hinglish, not vice versa
    if hi_score >= en_score:
        return ("hinglish", min(1.0, 0.5 + 0.1 * hi_score))
    if fallback in ("hinglish", "hi") and hi_score == 0 and all(w in LOANWORDS for w in toks if w in ENGLISH):
        # "tomorrow evening" / "send link" inside a Hinglish chat is still a Hinglish chat
        return (fallback, 0.3)
    if len(toks) <= 2 and fallback and fallback != "en" and hi_score == 0 and en_score <= 1:
        # e.g. "STOP" / "ok" inside a Tamil or Hindi chat: keep the conversation language
        return (fallback, 0.3)
    return ("en", min(1.0, 0.5 + 0.1 * en_score))


TN_CITIES = {"chennai", "coimbatore", "madurai", "tiruchirappalli", "trichy", "salem", "tirunelveli", "vellore", "erode", "tiruppur", "thoothukudi", "thanjavur"}
HINDI_BELT = {"lucknow", "kanpur", "patna", "varanasi", "allahabad", "prayagraj", "agra", "meerut", "ghaziabad", "noida", "gaya",
              "jaipur", "bhopal", "indore", "gwalior", "delhi", "new delhi", "gurugram", "gurgaon", "faridabad", "dehradun", "ranchi", "muzaffarpur", "bareilly", "aligarh", "gorakhpur", "jodhpur"}


def opening_language(preferred: str | None, city: str | None, allowed: list[str] | None = None) -> str:
    allowed = allowed or list(SUPPORTED)
    lang = None
    if preferred in SUPPORTED:
        lang = preferred
    else:
        c = (city or "").strip().lower()
        if c in TN_CITIES:
            lang = "ta"
        elif c in HINDI_BELT:
            lang = "hinglish"
        else:
            lang = "en"
    if lang not in allowed:
        lang = "en" if "en" in allowed else allowed[0]
    return lang
