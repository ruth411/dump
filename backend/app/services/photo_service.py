"""Members add photos to an album through the API (TASK-6)."""

import asyncio
import hashlib
from uuid import UUID, uuid4

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Photo
from app.schemas.photos import UploadedPhoto, UploadResult
from app.services import images, photo_outbox
from app.services.photo_jobs import PhotoJobs
from app.services.storage import PhotoStorage
from app.services.storage_keys import original_key
from app.services.trip_service import get_trip

MAX_FILES = 10
MAX_FILE_BYTES = 50 * 1024 * 1024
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

    Good files are kept even if others in the batch are rejected. Processing
    is queued only after the photos are committed.
    """
    if not files:
        raise HTTPException(422, "Send at least one photo")
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"Send at most {MAX_FILES} photos at a time")
    await get_trip(session, trip_id, user_id)

    results: list[UploadResult] = []
    new: list[UUID] = []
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
        photo = await _add(session, trip_id, user_id, data, digest, info)
        if photo is None:
            # Another request stored the same bytes just now.
            existing = await _find(session, trip_id, user_id, digest)
            results.append(_result(name, "already_uploaded", existing))
            continue
        try:
            await asyncio.to_thread(storage.put, photo.s3_key, data, info.content_type)
        except Exception as error:
            await session.rollback()
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Photo storage is unavailable; try again",
            ) from error
        new.append(photo.id)
        results.append(_result(name, "accepted", photo))
    await session.commit()
    # Committed photos still processing are owed a job: the sweep sends any
    # that this can't (TASK-87).
    await photo_outbox.send_new_photos(session, jobs, new)
    return results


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


async def _add(
    session: AsyncSession,
    trip_id: UUID,
    user_id: UUID,
    data: bytes,
    digest: str,
    info: images.ImageInfo,
) -> Photo | None:
    """The new row, or None if the same upload won a race to the database."""
    photo_id = uuid4()
    photo = Photo(
        id=photo_id,
        trip_id=trip_id,
        uploaded_by=user_id,
        s3_key=original_key(trip_id, photo_id),
        width=info.width,
        height=info.height,
        file_size_bytes=len(data),
        content_sha256=digest,
        status="processing",
    )
    try:
        async with session.begin_nested():
            session.add(photo)
    except IntegrityError:
        return None
    return photo


def _result(name: str, outcome: str, photo: Photo | None) -> UploadResult:
    assert photo is not None  # noqa: S101 (a conflicting row always exists)
    return UploadResult(
        filename=name,
        outcome=outcome,
        photo=UploadedPhoto(id=photo.id, status=photo.status),
    )


def _rejected(name: str, error: str) -> UploadResult:
    return UploadResult(filename=name, outcome="rejected", error=error)
