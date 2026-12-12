"""Finish an uploaded photo: fingerprints, metadata, thumbnail, duplicates."""

import asyncio
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Photo
from app.services import duplicates, images
from app.services.images import UnreadablePhoto
from app.services.storage import PhotoStorage

__all__ = ["UnreadablePhoto", "mark_failed", "process_photo", "thumbnail_key"]


def thumbnail_key(trip_id: UUID, photo_id: UUID) -> str:
    return f"trips/{trip_id}/photos/{photo_id}/thumbnail.jpg"


async def process_photo(
    sessions: async_sessionmaker[AsyncSession],
    storage: PhotoStorage,
    photo_id: UUID,
) -> None:
    """Safe to run more than once: only a photo still processing is touched.

    Raises UnreadablePhoto (after marking the photo failed) for a damaged file;
    other errors, such as storage outages, are left for the job to retry.
    """
    async with sessions() as session:
        photo = await session.get(Photo, photo_id)
        if photo is None or photo.status != "processing":
            return
        original, trip_id = photo.s3_key, photo.trip_id
    data = await asyncio.to_thread(storage.get, original)
    try:
        result = await asyncio.to_thread(images.process, data)
    except UnreadablePhoto:
        await mark_failed(sessions, photo_id)
        raise
    key = thumbnail_key(trip_id, photo_id)
    await asyncio.to_thread(storage.put, key, result.thumbnail, "image/jpeg")

    async with sessions() as session:
        # Album lock first, then the photo: the same order every time.
        await duplicates.lock_album(session, trip_id)
        photo = await session.get(Photo, photo_id, with_for_update=True)
        if photo is None or photo.status != "processing":
            # Deleted (or finished by another run) while we worked.
            if photo is None:
                await asyncio.to_thread(storage.delete, [key])
            return
        photo.phash = result.phash
        photo.dhash = result.dhash
        photo.taken_at = result.taken_at
        photo.latitude = result.latitude
        photo.longitude = result.longitude
        photo.camera_model = result.camera_model
        photo.thumbnail_s3_key = key
        photo.status = "ready"
        await session.flush()
        await duplicates.assign_group(session, photo)
        await session.commit()


async def mark_failed(
    sessions: async_sessionmaker[AsyncSession], photo_id: UUID
) -> None:
    """Give up on a photo that is still processing; a finished one stays."""
    async with sessions() as session:
        await session.execute(
            update(Photo)
            .where(Photo.id == photo_id, Photo.status == "processing")
            .values(status="failed")
        )
        await session.commit()
