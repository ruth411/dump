"""Worker jobs for photos (TASK-8, TASK-73)."""

import asyncio
import logging
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import DatabaseSettings, StorageSettings
from app.services import photo_processing
from app.services.photo_jobs import DELETE_PHOTO_FILES, PROCESS_PHOTO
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
            _storage(),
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


# Deleting files: waits of 1 minute doubling to about 2 hours; about 4 hours in all.
DELETE_RETRIES = 8
DELETE_RETRY_BASE_SECONDS = 60


@celery_app.task(bind=True, name=DELETE_PHOTO_FILES, max_retries=DELETE_RETRIES)
def delete_photo_files(self, keys: list[str]) -> None:
    """Retried so a storage outage never blocks deleting an album."""
    try:
        _storage().delete(keys)
    except Exception as error:
        if self.request.retries >= self.max_retries:
            logger.error("Gave up deleting %d photo files", len(keys))
            raise
        raise self.retry(
            exc=error, countdown=DELETE_RETRY_BASE_SECONDS * 2**self.request.retries
        ) from error


def _storage() -> S3Storage:
    return S3Storage.from_settings(StorageSettings())
