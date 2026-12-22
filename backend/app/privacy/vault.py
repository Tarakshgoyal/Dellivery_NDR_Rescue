"""PII masking for anything that leaves our process towards an LLM, and for logs.

mask() swaps phones, pincodes, AWBs, emails, the customer's name and address fragments
for placeholder tokens and returns a vault to restore them in the model's output.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
PIN = re.compile(r"(?<!\d)[1-9]\d{5}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
AWB = re.compile(r"\b(?:DLV|AWB)[A-Z0-9]{6,}\b", re.I)
LONGNUM = re.compile(r"(?<!\d)\d{7,}(?!\d)")
HOUSE = re.compile(r"\b(?:flat|house|h\.?\s*no\.?|plot|door|shop|block|apt|apartment)\s*[\w/-]+", re.I)
UPI = re.compile(r"\b[\w.-]+@(?:ok\w+|ybl|paytm|upi|apl|ibl|axl)\b", re.I)


@dataclass
class Vault:
    mapping: dict[str, str] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)

    def _token(self, kind: str, value: str) -> str:
        for tok, val in self.mapping.items():
            if val == value and tok.startswith(f"[{kind}"):
                return tok
        n = self.counters.get(kind, 0) + 1
        self.counters[kind] = n
        tok = f"[{kind}_{n}]"
        self.mapping[tok] = value
        return tok

    def restore(self, text: str) -> str:
        for tok, val in self.mapping.items():
            text = text.replace(tok, val)
        return text


def mask(text: str, *, names: list[str] | None = None, address_parts: list[str] | None = None, vault: Vault | None = None) -> tuple[str, Vault]:
    v = vault or Vault()
    out = text or ""
    for part in sorted([p for p in (address_parts or []) if p and len(p) > 3], key=len, reverse=True):
        out = re.sub(re.escape(part), lambda m: v._token("ADDRESS", m.group(0)), out, flags=re.I)
    for nm in sorted([n for n in (names or []) if n and len(n) > 1], key=len, reverse=True):
        for piece in {nm, *nm.split()}:
            if len(piece) > 2:
                out = re.sub(rf"\b{re.escape(piece)}\b", lambda m: v._token("NAME", m.group(0)), out, flags=re.I)
    out = EMAIL.sub(lambda m: v._token("EMAIL", m.group(0)), out)
    out = UPI.sub(lambda m: v._token("UPI", m.group(0)), out)
    out = AWB.sub(lambda m: v._token("AWB", m.group(0)), out)
    out = PHONE.sub(lambda m: v._token("PHONE", m.group(0)), out)
    out = PIN.sub(lambda m: v._token("PINCODE", m.group(0)), out)
    out = LONGNUM.sub(lambda m: v._token("NUMBER", m.group(0)), out)
    out = HOUSE.sub(lambda m: v._token("ADDRESS", m.group(0)), out)
    return out, v


TOKEN_QS = re.compile(r"((?:token|api_key|tms_api_key)=)[^&\s\"']+", re.I)
TG_TOKEN = re.compile(r"\bbot\d{5,}:[A-Za-z0-9_-]{20,}")  # Telegram bot token inside api.telegram.org URLs


def scrub(text: str) -> str:
    """One-way scrub for logs and exported traces."""
    t = TG_TOKEN.sub("bot***", str(text))
    t = TOKEN_QS.sub(r"\1***", t)
    t = EMAIL.sub("[EMAIL]", t)
    t = UPI.sub("[UPI]", t)
    t = PHONE.sub("[PHONE]", t)
    t = PIN.sub("[PINCODE]", t)
    t = LONGNUM.sub("[NUMBER]", t)
    t = HOUSE.sub("[ADDRESS]", t)
    return t


def mask_phone_display(phone: str) -> str:
    d = re.sub(r"\D", "", phone or "")
    return f"{d[:2]}XXXXXX{d[-2:]}" if len(d) >= 6 else "XXXX"


class PIIScrubFilter(logging.Filter):
    """Attach to every handler: no phone numbers / pincodes / addresses ever reach log sinks."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        if isinstance(record.args, tuple) and record.args and record.name.startswith("uvicorn"):
            # uvicorn's formatters unpack record.args (e.g. 5 values for an access line): scrub each, keep the shape
            record.args = tuple(scrub(a) if isinstance(a, str) else a for a in record.args)
            return True
        record.msg = scrub(msg)
        record.args = ()
        return True


def install_log_scrubber() -> None:
    root = logging.getLogger()
    f = PIIScrubFilter()
    if not root.handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for h in root.handlers:
        h.addFilter(f)
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "httpx", "tms", "app"):
        lg = logging.getLogger(name)
        for h in lg.handlers:
            h.addFilter(f)
        lg.addFilter(f)
