"""Build preference pairs for distilling a small student (Qwen-0.5B/1.5B LoRA) via DPO.

chosen   = verified behaviour: the ops agent's message/resolution after a takeover, or a bot turn
           from a conversation with reward >= 0.3 (TMS-confirmed outcome)
rejected = the bot turn the ops agent overrode, or a bot turn from a vetoed / negative trace

  python -m ml.dpo_export          # reads ml/data/traces.jsonl -> ml/data/dpo_pairs.jsonl
Format is TRL DPOTrainer-ready: {"prompt", "chosen", "rejected"} (all PII-scrubbed).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "ml" / "data"


def _prompt(turns: list[dict], upto: int, reason: str, lang: str) -> str:
    hist = "\n".join(f"{t['role']}: {t['text']}" for t in turns[:upto])
    return f"[reason={reason} lang={lang}]\n{hist}\nbot:"


def build() -> dict:
    src = DATA / "traces.jsonl"
    if not src.exists():
        return {"pairs": 0, "note": "run ml.harvest first"}
    good: dict[tuple, str] = {}
    pairs = []
    rows = [json.loads(line) for line in open(src, encoding="utf-8")]
    for r in rows:
        turns = r["turns"]
        for i, t in enumerate(turns):
            if t["role"] == "agent":
                # the bot turn just before a human message is the 'rejected' one
                prev_bot = next((turns[j] for j in range(i - 1, -1, -1) if turns[j]["role"] == "bot"), None)
                if prev_bot:
                    pairs.append({"prompt": _prompt(turns, i - 1, r["reason"], r["lang"]), "chosen": t["text"], "rejected": prev_bot["text"], "source": "ops_takeover"})
        if r["reward"] is not None and r["reward"] >= 0.3:
            for i, t in enumerate(turns):
                if t["role"] == "bot" and i > 0 and turns[i - 1]["role"] == "customer":
                    good[(r["reason"], r["lang"], turns[i - 1]["text"][:40])] = t["text"]
    for r in rows:
        if r["reward"] is not None and r["reward"] < 0:
            turns = r["turns"]
            for i, t in enumerate(turns):
                if t["role"] == "bot" and i > 0 and turns[i - 1]["role"] == "customer":
                    ch = good.get((r["reason"], r["lang"], turns[i - 1]["text"][:40]))
                    if ch and ch != t["text"]:
                        pairs.append({"prompt": _prompt(turns, i, r["reason"], r["lang"]), "chosen": ch, "rejected": t["text"], "source": "reward_contrast"})
    out = DATA / "dpo_pairs.jsonl"
    with open(out, "w", encoding="utf-8") as f:
        for p in pairs:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    return {"pairs": len(pairs), "out": str(out)}


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    print(json.dumps(build(), indent=2))
