from __future__ import annotations

from pathlib import Path

import yaml
from sqlalchemy import select

from ..agent.orchestrator import BrandCfg
from ..config import get_settings
from ..db.models import BrandConfig
from ..db.session import sessionmaker

SEED = Path(__file__).with_name("config.yaml")
_cache: dict[str, dict] = {}


def _seed() -> dict[str, dict]:
    return yaml.safe_load(SEED.read_text(encoding="utf-8")) or {}


def default_cfg() -> dict:
    return dict(_seed().get("_default", {}))


async def load_all() -> dict[str, dict]:
    seed = _seed()
    base = seed.get("_default", {})
    out: dict[str, dict] = {k: {**base, **(v or {})} for k, v in seed.items() if k != "_default"}
    async with sessionmaker()() as s:
        for row in (await s.execute(select(BrandConfig))).scalars():
            out[row.brand] = {**base, **out.get(row.brand, {}), **(row.config or {})}
    _cache.clear()
    _cache.update(out)
    return out


async def save(brand: str, cfg: dict) -> dict:
    async with sessionmaker()() as s:
        row = await s.get(BrandConfig, brand)
        if row is None:
            row = BrandConfig(brand=brand, config=cfg)
            s.add(row)
        else:
            row.config = cfg
        await s.commit()
    await load_all()
    return _cache.get(brand, cfg)


def get(brand: str) -> BrandCfg:
    base = default_cfg()
    c = {**base, **_cache.get(brand, {})}
    return BrandCfg(
        tone=c.get("tone", "friendly"),
        allowed_actions=tuple(c.get("allowed_actions") or ("reattempt", "address", "payment-mode", "rto")),
        languages=tuple(c.get("languages") or ("en", "hi", "hinglish", "ta")),
        ops_contact=c.get("ops_contact") or get_settings().ops_contact,
    )
