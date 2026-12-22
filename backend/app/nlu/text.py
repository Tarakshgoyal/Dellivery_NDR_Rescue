from __future__ import annotations

import re
import unicodedata

_PUNCT = re.compile(r"[!?.,;:\"'()\[\]{}।|\-–—/\\*_~`]+")


def norm(text: str) -> str:
    """Lowercase, NFC, punctuation -> space, collapse whitespace. Keeps Devanagari/Tamil marks."""
    t = unicodedata.normalize("NFC", text or "").lower()
    t = t.replace("'", "").replace("\u2019", "")  # don't -> dont, so negations survive normalisation
    t = _PUNCT.sub(" ", t)
    return " ".join(t.split())


def has_any(t: str, phrases: list[str] | tuple[str, ...] | set[str]) -> str | None:
    """Phrase match on a normalised string. Latin phrases match on word boundaries,
    Indic phrases need a word start but may carry suffixes (Tamil/Hindi)."""
    padded = f" {t} "
    for p in phrases:
        if not p:
            continue
        p = p.replace("'", "")
        if p.isascii():
            if f" {p} " in padded:
                return p
        else:
            # Indic: suffixes attach on the right (நாளைக்கு), so only require a left boundary
            i = padded.find(" " + p)
            if i != -1:
                return p
    return None


def words(t: str) -> list[str]:
    return t.split()
