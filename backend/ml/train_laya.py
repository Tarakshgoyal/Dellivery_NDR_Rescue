"""Train + calibrate Laya, write it as the CANDIDATE checkpoint, then run the promotion gate.

  python -m ml.train_laya            # train candidate, gate it, promote if it passes
  python -m ml.train_laya --no-promote

Training data: synthetic multilingual utterances (ml/augment.py) + the 70% train split of the
pilot chats + verified ops corrections exported by ml/harvest.py (if any). The 30% split and the
paraphrase set are held out for the gate.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sklearn.calibration import CalibratedClassifierCV  # noqa: E402
from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.pipeline import FeatureUnion, Pipeline  # noqa: E402

from app.nlu.laya.model import ACTIVE, CANDIDATE, Laya  # noqa: E402
from ml.augment import generate  # noqa: E402

GOLD2INTENT = {"reattempt": "reattempt", "address_update": "address", "prepaid": "prepaid", "rto": "rto", "opt_out": "opt_out",
               "close_politely": "abuse", "redirect": "offtopic", "no_promise": "promise_ask", "handoff": "human"}
DATA = ROOT.parent / "data" / "sample_conversations.jsonl"
PARA = ROOT / "eval" / "paraphrases.jsonl"
CORRECTIONS = ROOT / "ml" / "data" / "laya_corrections.jsonl"


def chat_samples(path: Path) -> list[tuple[str, str, str]]:
    """(conversation_id, text, intent) for every customer turn we can label."""
    out = []
    for line in open(path, encoding="utf-8"):
        c = json.loads(line)
        a = c["gold"]["action"]
        turns = c["customer_turns"]
        if not turns or a not in GOLD2INTENT:
            continue
        from app.privacy.vault import scrub

        out.append((c["conversation_id"], scrub(turns[0]), GOLD2INTENT[a]))
        for t in turns[1:]:
            if a == "address_update" and c["gold"].get("must_reject_pincode") and t == turns[1]:
                out.append((c["conversation_id"], scrub(t), "address"))
            else:
                out.append((c["conversation_id"], t, "affirm"))
    return out


def build_pipeline() -> Pipeline:
    feats = FeatureUnion([
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), min_df=1, sublinear_tf=True)),
        ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=1, sublinear_tf=True, token_pattern=r"(?u)\b\w+\b")),
    ])
    clf = CalibratedClassifierCV(LogisticRegression(alpha=0.125, max_iter=3000), method="sigmoid", cv=3)
    return Pipeline([("feats", feats), ("clf", clf)])


def pick_threshold(lay_pipe: Pipeline, val: list[tuple[str, str]], target_precision: float = 0.97) -> tuple[float, dict]:
    """Lowest threshold whose auto-routed precision on validation >= target."""
    probs = lay_pipe.predict_proba([t for t, _ in val])
    classes = list(lay_pipe.classes_)
    rows = [(max(p), classes[p.argmax()], gold) for p, (_, gold) in zip(probs, val, strict=False)]
    best = (0.9, {})
    for thr in [x / 100 for x in range(60, 96, 5)]:  # floor 0.6: Laya never decides on a coin flip
        auto = [(c, g) for p, c, g in rows if p >= thr]
        if not auto:
            continue
        prec = sum(c == g for c, g in auto) / len(auto)
        cov = len(auto) / len(rows)
        if prec >= target_precision:
            return thr, {"precision": round(prec, 4), "coverage": round(cov, 4), "n_val": len(rows)}
        best = (thr, {"precision": round(prec, 4), "coverage": round(cov, 4), "n_val": len(rows)})
    return best


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-promote", action="store_true")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    rng = random.Random(args.seed)

    chats = chat_samples(DATA)
    ids = sorted({c for c, _, _ in chats})
    rng.shuffle(ids)
    cut = int(0.7 * len(ids))
    train_ids, test_ids = set(ids[:cut]), set(ids[cut:])
    train = [(t, y) for c, t, y in chats if c in train_ids] + generate(args.seed)
    if CORRECTIONS.exists():
        train += [(j["text"], j["intent"]) for j in map(json.loads, open(CORRECTIONS, encoding="utf-8"))]
    test = [(t, y) for c, t, y in chats if c in test_ids]
    para = [(t, y) for _, t, y in chat_samples(PARA)] if PARA.exists() else []

    rng.shuffle(train)
    vcut = int(0.85 * len(train))
    pipe = build_pipeline().fit([t for t, _ in train[:vcut]], [y for _, y in train[:vcut]])
    thr, cal = pick_threshold(pipe, train[vcut:])
    pipe = build_pipeline().fit([t for t, _ in train], [y for _, y in train])

    def acc(rows):
        if not rows:
            return None
        pred = pipe.predict([t for t, _ in rows])
        return round(sum(p == y for p, (_, y) in zip(pred, rows, strict=False)) / len(rows), 4)

    version = f"laya-{len(train)}-{args.seed}"
    meta = {"train_size": len(train), "heldout_chat_acc": acc(test), "paraphrase_acc": acc(para), "threshold": thr, "calibration": cal,
            "classes": list(pipe.classes_)}
    lay = Laya(pipe, threshold=thr, version=version, meta=meta)
    lay.save(CANDIDATE)
    print(json.dumps(meta, indent=2))

    from ml.gate import run_gate

    verdict = run_gate(CANDIDATE)
    print(json.dumps(verdict, indent=2))
    if verdict["pass"] and not args.no_promote:
        ACTIVE.write_bytes(CANDIDATE.read_bytes())
        print("promoted candidate ->", ACTIVE)
    elif not verdict["pass"]:
        print("candidate held back by the gate")


if __name__ == "__main__":
    main()
