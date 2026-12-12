"""Worker jobs for photos (TASK-8)."""

import asyncio
import logging
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import DatabaseSettings, StorageSettings
from app.services import photo_processing
from app.services.photo_jobs import PROCESS_PHOTO
from app.services.storage import S3Storage
from app.tasks import celery_app

logger = logging.getLogger(__name__)
# Waits of 30 s, 1, 2, 4 and 8 minutes: about a quarter of an hour in all.
RETRY_BASE_SECONDS = 30


@celery_app.task(bind=True, name=PROCESS_PHOTO, max_retries=5)
def process_photo(self, photo_id: str) -> None:
    """Retries storage and database trouble; a damaged file fails at once."""
    try:
        asyncio.run(_process(photo_id))
    except photo_processing.UnreadablePhoto:
        logger.warning("Photo %s can't be read; marked failed", photo_id)
    except Exception as error:
        if self.request.retries >= self.max_retries:
            asyncio.run(_mark_failed(photo_id))
            raise
        raise self.retry(
            exc=error, countdown=RETRY_BASE_SECONDS * 2**self.request.retries
        ) from error


async def _process(photo_id: str) -> None:
    # Settings are read here, not at import, so the worker starts on REDIS_URL.
    engine = create_async_engine(str(DatabaseSettings().database_url))
    try:
        await photo_processing.process_photo(
            async_sessionmaker(engine, expire_on_commit=False),
            S3Storage.from_settings(StorageSettings()),
            UUID(photo_id),
        )
    finally:
        await engine.dispose()


async def _mark_failed(photo_id: str) -> None:
    engine = create_async_engine(str(DatabaseSettings().database_url))
    try:
        await photo_processing.mark_failed(async_sessionmaker(engine), UUID(photo_id))
    finally:
        await engine.dispose()
