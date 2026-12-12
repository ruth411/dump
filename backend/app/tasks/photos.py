"""Worker jobs for photos (TASK-8, TASK-73, TASK-87)."""

import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import DatabaseSettings, StorageSettings
from app.services import photo_outbox, photo_processing
from app.services.photo_jobs import (
    DELETE_PHOTO_FILES,
    PROCESS_PHOTO,
    SEND_PENDING_PHOTO_JOBS,
    CeleryPhotoJobs,
)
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


@celery_app.task(name=DELETE_PHOTO_FILES)
def delete_photo_files(cleanup_id: str) -> None:
    """Deletes a storage clean-up's files, then the row. Not retried here:
    the row stays until it succeeds, and the sweep sends it again."""
    asyncio.run(_with_sessions(photo_outbox.run_cleanup, _storage(), UUID(cleanup_id)))


@celery_app.task(name=SEND_PENDING_PHOTO_JOBS)
def send_pending_photo_jobs() -> None:
    """Every minute (beat): sends photo jobs that were never sent or were lost."""
    asyncio.run(_sweep())


async def _sweep() -> None:
    engine = create_async_engine(str(DatabaseSettings().database_url))
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            await photo_outbox.sweep(session, CeleryPhotoJobs(), datetime.now(UTC))
    finally:
        await engine.dispose()


async def _with_sessions(work, *args) -> None:  # noqa: ANN001
    engine = create_async_engine(str(DatabaseSettings().database_url))
    try:
        await work(async_sessionmaker(engine, expire_on_commit=False), *args)
    finally:
        await engine.dispose()


def _storage() -> S3Storage:
    return S3Storage.from_settings(StorageSettings())
