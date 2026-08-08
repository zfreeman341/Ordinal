from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ordinal_api.api.drafts import router as drafts_router
from ordinal_api.api.health import router as health_router
from ordinal_api.api.rankings import router as rankings_router
from ordinal_api.config import Settings, get_settings
from ordinal_api.persistence.database import Database


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()
    database = Database(app_settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database.initialize()
        app.state.database = database
        yield
        database.close()

    app = FastAPI(
        title=app_settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(app_settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router, prefix=app_settings.api_prefix)
    app.include_router(drafts_router, prefix=app_settings.api_prefix)
    app.include_router(rankings_router, prefix=app_settings.api_prefix)
    return app


app = create_app()


def run() -> None:
    uvicorn.run("ordinal_api.main:app", host="127.0.0.1", port=8000, reload=True)
