"""Getting photo jobs to the worker even if the broker or API fails (TASK-87).

What is owed is saved with the change it belongs to, in the same transaction:
a photo whose status is `processing`, or a `storage_cleanups` row with the
keys to delete. After the commit the API sends the job at once; if that
fails, or the job is later lost, the sweep (every minute, in the worker)
sends it again. Jobs are safe to run twice, so sending twice is harmless.
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Photo, StorageCleanup
from app.services.photo_jobs import PhotoJobs
from app.services.storage import PhotoStorage

logger = logging.getLogger(__name__)

# The API sends new work itself; the sweep only steps in after this.
FIRST_SEND_GRACE = timedelta(minutes=1)
# Processing retries for about a quarter of an hour; still processing after
# this means the job was lost.
RESEND_PHOTO_AFTER = timedelta(minutes=20)
RESEND_CLEANUP_AFTER = timedelta(minutes=10)
SWEEP_BATCH = 500


async def send_new_photos(
    session: AsyncSession, jobs: PhotoJobs, ids: list[UUID]
) -> None:
    """After an upload commits: send each processing job, noting which went."""
    sent = []
    for photo_id in ids:
        try:
            jobs.process(photo_id)
        except Exception:
            logger.warning("Couldn't queue processing; the sweep will", exc_info=True)
            break
        sent.append(photo_id)
    if sent:
        await session.execute(
            update(Photo).where(Photo.id.in_(sent)).values(queued_at=func.now())
        )
        await session.commit()


def new_cleanup(
    keys: list[str], due_in: timedelta = FIRST_SEND_GRACE
) -> StorageCleanup:
    """A clean-up to add in the transaction that orphans these files."""
    return StorageCleanup(keys=keys, due_at=datetime.now(UTC) + due_in)


async def send_cleanup(
    session: AsyncSession, jobs: PhotoJobs, cleanup_id: UUID
) -> None:
    """After the commit: send it now; if that fails, the sweep will."""
    try:
        jobs.delete_files(cleanup_id)
    except Exception:
        logger.warning("Couldn't queue file deletion; the sweep will", exc_info=True)
        return
    await session.execute(
        update(StorageCleanup)
        .where(StorageCleanup.id == cleanup_id)
        .values(due_at=datetime.now(UTC) + RESEND_CLEANUP_AFTER)
    )
    await session.commit()


async def sweep(session: AsyncSession, jobs: PhotoJobs, now: datetime) -> None:
    """Send every job owed and not sent recently. Stops if the broker fails;
    whatever wasn't sent stays owed for the next sweep."""
    try:
        photos = await session.scalars(
            select(Photo)
            .where(
                Photo.status == "processing",
                or_(
                    and_(
                        Photo.queued_at.is_(None),
                        Photo.uploaded_at < now - FIRST_SEND_GRACE,
                    ),
                    Photo.queued_at < now - RESEND_PHOTO_AFTER,
                ),
            )
            .order_by(Photo.uploaded_at)
            .limit(SWEEP_BATCH)
            .with_for_update(skip_locked=True)
        )
        for photo in photos:
            jobs.process(photo.id)
            photo.queued_at = now
        cleanups = await session.scalars(
            select(StorageCleanup)
            .where(StorageCleanup.due_at <= now)
            .order_by(StorageCleanup.due_at)
            .limit(SWEEP_BATCH)
            .with_for_update(skip_locked=True)
        )
        for cleanup in cleanups:
            jobs.delete_files(cleanup.id)
            cleanup.due_at = now + RESEND_CLEANUP_AFTER
    except Exception:
        logger.warning("Sweep stopped early; the rest waits", exc_info=True)
    finally:
        await session.commit()


async def run_cleanup(
    sessions: async_sessionmaker[AsyncSession],
    storage: PhotoStorage,
    cleanup_id: UUID,
) -> None:
    """Delete the files, then the row. A failure leaves the row for the sweep."""
    async with sessions() as session:
        row = await session.get(StorageCleanup, cleanup_id)
        if row is None:
            return
        keys = list(row.keys)
    await asyncio.to_thread(storage.delete, keys)
    async with sessions() as session:
        await session.execute(
            delete(StorageCleanup).where(StorageCleanup.id == cleanup_id)
        )
        await session.commit()
