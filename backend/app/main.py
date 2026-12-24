from __future__ import annotations

import logging
from contextlib import asynccontextmanager

try:  # corporate/AV TLS interception: trust the OS certificate store when available
    import truststore

    truststore.inject_into_ssl()
except Exception:  # noqa: BLE001
    pass

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .activity import ActivityMiddleware
from .agent import service
from .api import auth, chat, metrics, ops, telegram_hook, webhooks
from .api import eval as eval_api
from .brands import store as brand_store
from .channels import telegram
from .config import get_settings
from .db.session import create_all, dispose, engine_name, ping
from .llm.router import get_router
from .privacy.vault import install_log_scrubber
from .workers.loops import start_background

log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    install_log_scrubber()
    await create_all()
    await brand_store.load_all()
    get_router().on_llm_call = service.log_llm_call
    tasks = start_background()
    tg = await telegram.start()
    if tg is not None:
        tasks.append(tg)
    log.info("NDR rescue API up (eval hooks %s)", "ON" if get_settings().eval_hooks_enabled else "off")
    yield
    for t in tasks:
        t.cancel()
    if (bot := telegram.get_bot()) is not None:
        await bot.close()
    await dispose()


def create_app() -> FastAPI:
    st = get_settings()
    app = FastAPI(title="Dellivery NDR Rescue", version="1.0.0", lifespan=lifespan)
    origins = [o.strip() for o in st.cors_origins.split(",") if o.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=origins or ["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
    app.add_middleware(ActivityMiddleware)
    for r in (auth.router, telegram_hook.router, eval_api.router, ops.router, metrics.router, chat.router, webhooks.router):
        app.include_router(r)

    @app.get("/healthz")
    async def healthz(db: bool = False):
        # always 200 so Render's health check never restarts the API over a slow database.
        # The database is only checked on ?db=1 (the console's wake screen): frequent pings must not keep it awake.
        return {"ok": True, **({"db": await ping(), "db_engine": engine_name()} if db else {}), "eval_hooks": st.eval_hooks_enabled, "router_mode": get_router().mode}

    @app.get("/")
    async def root():
        return {"service": "dellivery-ndr-rescue", "docs": "/docs", "health": "/healthz"}

    return app


app = create_app()
