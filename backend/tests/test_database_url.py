"""DATABASE_URL forms the app must accept: blank, Render, and hosted Postgres with libpq options."""
from sqlalchemy.engine import make_url

from app.config import DEFAULT_DB, Settings
from app.db.session import _normalise


def test_blank_url_falls_back_to_sqlite(monkeypatch):
    # .env.example ships `DATABASE_URL=`; a fresh clone must still start
    monkeypatch.setenv("DATABASE_URL", "")
    assert Settings().database_url == DEFAULT_DB


def test_render_url_gets_the_async_driver():
    assert _normalise("postgres://u:p@h/d") == "postgresql+asyncpg://u:p@h/d"


def test_hosted_postgres_options_are_translated():
    u = make_url(_normalise("postgresql://u:p%40ss@h.neon.tech/d?sslmode=require&channel_binding=require"))
    assert u.drivername == "postgresql+asyncpg"
    assert u.password == "p@ss"
    assert dict(u.query) == {"ssl": "require"}
