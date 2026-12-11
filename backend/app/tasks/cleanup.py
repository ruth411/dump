"""Scheduled clean-up of expired sign-in records (TASK-70)."""

import asyncio

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import DatabaseSettings
from app.services import auth_service
from app.tasks import celery_app


@celery_app.task(name="app.tasks.cleanup.delete_stale_auth_rows")
def delete_stale_auth_rows() -> dict[str, int]:
    """Runs daily from the beat schedule; safe to run more often."""
    tokens, nonces = asyncio.run(_delete())
    return {"refresh_tokens": tokens, "sign_in_nonces": nonces}


async def _delete() -> tuple[int, int]:
    # Read here, not at import, so the worker starts with only REDIS_URL.
    engine = create_async_engine(str(DatabaseSettings().database_url))
    try:
        async with async_sessionmaker(engine)() as session:
            return await auth_service.delete_stale_auth_rows(session)
    finally:
        await engine.dispose()
