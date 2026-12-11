"""FastAPI application entry point."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import Settings
from app.routers import auth, friends, photos, trips, users
from app.services.apple import AppleTokenVerifier
from app.services.photo_jobs import CeleryPhotoJobs
from app.services.storage import S3Storage


class HealthResponse(BaseModel):
    """Process liveness; this does not assert dependency readiness."""

    status: Literal["ok"] = "ok"


def create_app(
    settings: Settings | None = None,
    apple_verifier: AppleTokenVerifier | None = None,
) -> FastAPI:
    """Create an application with an isolated engine and session factory."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config = settings if settings is not None else Settings()
        engine = create_async_engine(str(config.database_url), pool_pre_ping=True)
        app.state.session_factory = async_sessionmaker(engine, expire_on_commit=False)
        app.state.settings = config
        app.state.apple_verifier = apple_verifier or AppleTokenVerifier(
            config.apple_bundle_id
        )
        app.state.storage = S3Storage.from_settings(config)
        app.state.photo_jobs = CeleryPhotoJobs()
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="Dump API", version="0.1.0", lifespan=lifespan)

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse()

    app.include_router(auth.router)
    app.include_router(trips.router)
    app.include_router(users.router)
    app.include_router(friends.router)
    app.include_router(photos.router)
    return app


app = create_app()
