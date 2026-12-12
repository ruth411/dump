"""Members add photos to an album through the API (TASK-6)."""

import asyncio
import hashlib
import logging
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Photo, StorageCleanup
from app.schemas.photos import UploadedPhoto, UploadResult
from app.services import images, photo_outbox
from app.services.photo_jobs import PhotoJobs
from app.services.storage import PhotoStorage
from app.services.storage_keys import original_key
from app.services.trip_service import get_trip

logger = logging.getLogger(__name__)

MAX_FILES = 10
MAX_FILE_BYTES = 50 * 1024 * 1024
# An upload unfinished this long was abandoned; its stored file is deleted.
ABANDONED_AFTER = timedelta(hours=1)
NOT_A_PHOTO = "Not a JPEG, PNG or HEIC photo"
TOO_LARGE = "Larger than 50 MB"


async def upload_photos(
    session: AsyncSession,
    storage: PhotoStorage,
    jobs: PhotoJobs,
    trip_id: UUID,
    user_id: UUID,
    files: list[UploadFile],
) -> list[UploadResult]:
    """Store each good file as a new photo; one result per file, in order.

    Each file is saved on its own, so good files are kept even if others in
    the batch are rejected or storage fails partway (then 503). Processing is
    queued only after the photos are committed.
    """
    if not files:
        raise HTTPException(422, "Send at least one photo")
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"Send at most {MAX_FILES} photos at a time")
    await get_trip(session, trip_id, user_id)

    results: list[UploadResult] = []
    new: list[UUID] = []
    try:
        for file in files:
            name = file.filename or ""
            data = await file.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES:
                results.append(_rejected(name, TOO_LARGE))
                continue
            info = images.inspect(data)
            if info is None:
                results.append(_rejected(name, NOT_A_PHOTO))
                continue
            digest = hashlib.sha256(data).hexdigest()
            existing = await _find(session, trip_id, user_id, digest)
            if existing is not None:
                results.append(_result(name, "already_uploaded", existing))
                continue
            outcome, photo = await _store(
                session, storage, trip_id, user_id, data, digest, info
            )
            if outcome == "accepted":
                new.append(photo.id)
            results.append(_result(name, outcome, photo))
    finally:
        # Photos saved so far are owed processing, even if a later file failed.
        await photo_outbox.send_new_photos(session, jobs, new)
    return results


async def _store(
    session: AsyncSession,
    storage: PhotoStorage,
    trip_id: UUID,
    user_id: UUID,
    data: bytes,
    digest: str,
    info: images.ImageInfo,
) -> tuple[str, Photo]:
    """One file as its own upload: listed for deletion, stored, then saved.

    Until its photo is saved, a storage clean-up lists the file, and saving
    the photo removes that clean-up in the same transaction. A failed or
    interrupted upload, even one whose file was written before storage's
    reply was lost, so leaves a clean-up for the sweep, never a file nobody
    can find (TASK-88). Earlier files in the batch stay saved.
    """
    photo_id = uuid4()
    key = original_key(trip_id, photo_id)
    pending = photo_outbox.new_cleanup([key], due_in=ABANDONED_AFTER)
    session.add(pending)
    await session.commit()
    try:
        await asyncio.to_thread(storage.put, key, data, info.content_type)
    except Exception as error:
        await _delete_soon(session, pending.id)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Photo storage is unavailable; try again",
        ) from error
    photo = Photo(
        id=photo_id,
        trip_id=trip_id,
        uploaded_by=user_id,
        s3_key=key,
        width=info.width,
        height=info.height,
        file_size_bytes=len(data),
        content_sha256=digest,
        status="processing",
    )
    if await _save_photo(session, photo, pending.id):
        return "accepted", photo
    await _delete_soon(session, pending.id)
    # Another request saved the same bytes just now, or the album is gone.
    existing = await _find(session, trip_id, user_id, digest)
    if existing is None:
        raise HTTPException(404, "Trip not found")
    return "already_uploaded", existing


async def _save_photo(session: AsyncSession, photo: Photo, pending_id: UUID) -> bool:
    """Saves the photo and drops its clean-up together; False on a conflict."""
    try:
        session.add(photo)
        await session.execute(
            delete(StorageCleanup).where(StorageCleanup.id == pending_id)
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        return False
    return True


async def _delete_soon(session: AsyncSession, cleanup_id: UUID) -> None:
    """The stored file won't be used: let the next sweep delete it."""
    try:
        await session.execute(
            update(StorageCleanup)
            .where(StorageCleanup.id == cleanup_id)
            .values(due_at=func.now())
        )
        await session.commit()
    except Exception:
        # It falls due anyway, ABANDONED_AFTER from now.
        await session.rollback()
        logger.warning("Couldn't bring a clean-up forward", exc_info=True)


async def _find(
    session: AsyncSession, trip_id: UUID, user_id: UUID, digest: str
) -> Photo | None:
    return await session.scalar(
        select(Photo).where(
            Photo.trip_id == trip_id,
            Photo.uploaded_by == user_id,
            Photo.content_sha256 == digest,
        )
    )


def _result(name: str, outcome: str, photo: Photo | None) -> UploadResult:
    assert photo is not None  # noqa: S101 (a conflicting row always exists)
    return UploadResult(
        filename=name,
        outcome=outcome,
        photo=UploadedPhoto(id=photo.id, status=photo.status),
    )


def _rejected(name: str, error: str) -> UploadResult:
    return UploadResult(filename=name, outcome="rejected", error=error)
