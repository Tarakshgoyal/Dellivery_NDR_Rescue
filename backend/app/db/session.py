from __future__ import annotations

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from ..config import get_settings
from .models import Base

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker | None = None


def _normalise(url: str) -> str:
    # Render gives postgres://...; SQLAlchemy async needs postgresql+asyncpg://
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    if url.startswith("postgresql+asyncpg://") and "?" in url:
        # Hosted Postgres (Neon, Supabase) appends libpq options that asyncpg does not know
        u = make_url(url)
        sslmode = u.query.get("sslmode")
        u = u.difference_update_query(["sslmode", "channel_binding"])
        if sslmode:
            u = u.update_query_dict({"ssl": sslmode})
        url = u.render_as_string(hide_password=False)
    return url


def init_engine(url: str | None = None) -> AsyncEngine:
    global _engine, _sessionmaker
    url = _normalise(url or get_settings().database_url)
    kw: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kw = {"connect_args": {"check_same_thread": False}}
    _engine = create_async_engine(url, **kw)
    _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def sessionmaker() -> async_sessionmaker:
    if _sessionmaker is None:
        init_engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def create_all() -> None:
    if _engine is None:
        init_engine()
    assert _engine is not None
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def ping(timeout_s: float = 3.0) -> bool:
    """True when the database answers a trivial query (used by /healthz and the console's wake screen)."""
    import asyncio

    from sqlalchemy import text

    if _engine is None:
        init_engine()
    assert _engine is not None
    try:
        async with asyncio.timeout(timeout_s):
            async with _engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 - any failure means "not ready yet"
        return False


def engine_name() -> str:
    """"postgresql" or "sqlite": shows a deploy that fell back to throwaway local storage."""
    return _engine.dialect.name if _engine is not None else ""


async def dispose() -> None:
    if _engine is not None:
        await _engine.dispose()
