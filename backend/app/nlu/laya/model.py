"""Laya: our 'System 1' intent classifier.

Char n-gram TF-IDF + logistic regression, probability-calibrated, trained on augmented
multilingual paraphrases (+ the training split of the pilot chats). ~ms per call, runs
locally (no PII leaves the box). It abstains below a calibrated threshold so a higher tier
(LLM teacher) or a clarifying question takes over.
"""
from __future__ import annotations

import pickle
from dataclasses import dataclass
from pathlib import Path

ARTIFACT_DIR = Path(__file__).resolve().parent / "artifacts"
ACTIVE = ARTIFACT_DIR / "laya_active.pkl"
CANDIDATE = ARTIFACT_DIR / "laya_candidate.pkl"


@dataclass
class LayaPrediction:
    intent: str
    confidence: float
    route: str  # auto | review | abstain
    top: list[tuple[str, float]]


class Laya:
    def __init__(self, pipeline, threshold: float = 0.6, review_band: float = 0.15, version: str = "v0", meta: dict | None = None):
        self.pipeline = pipeline
        self.threshold = threshold
        self.review_band = review_band
        self.version = version
        self.meta = meta or {}

    def predict(self, text: str) -> LayaPrediction:
        probs = self.pipeline.predict_proba([text])[0]
        classes = list(self.pipeline.classes_)
        ranked = sorted(zip(classes, probs, strict=False), key=lambda x: -x[1])
        intent, p = ranked[0]
        if p >= self.threshold:
            route = "auto"
        elif p >= self.threshold - self.review_band:
            route = "review"
        else:
            route = "abstain"
        return LayaPrediction(intent, float(p), route, [(c, round(float(q), 3)) for c, q in ranked[:3]])

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump({"pipeline": self.pipeline, "threshold": self.threshold, "review_band": self.review_band,
                         "version": self.version, "meta": self.meta}, f)

    @classmethod
    def load(cls, path: Path = ACTIVE) -> Laya | None:
        if not path.exists():
            return None
        with open(path, "rb") as f:
            d = pickle.load(f)  # noqa: S301 - our own artifact, written by ml/train_laya.py
        return cls(d["pipeline"], d["threshold"], d.get("review_band", 0.15), d.get("version", "v0"), d.get("meta"))


_active: Laya | None = None
_loaded = False


def get_laya() -> Laya | None:
    global _active, _loaded
    if not _loaded:
        _loaded = True
        try:
            _active = Laya.load()
        except Exception:  # noqa: BLE001 - a broken artifact must not break the agent
            _active = None
    return _active


def reload() -> Laya | None:
    global _loaded
    _loaded = False
    return get_laya()
