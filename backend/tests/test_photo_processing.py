"""TASK-8: the worker job that finishes an uploaded photo."""

import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from conftest import MemoryStorage, add_users, image_bytes
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Photo, Trip, TripMember
from app.services import photo_processing
from app.tasks import photos as photo_tasks

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)


async def stored_photo(
    sessions: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    data: bytes,
    trip_id: UUID | None = None,
) -> Photo:
    """A just-uploaded photo, as TASK-6 leaves it."""
    async with sessions() as session:
        if trip_id is None:
            [owner] = await add_users(sessions, f"u{uuid4().hex[:8]}")
            trip = Trip(
                name="Trip",
                date_start=datetime(2026, 6, 1).date(),
                date_end=datetime(2026, 6, 2).date(),
                created_by=owner,
            )
            session.add(trip)
            await session.flush()
            session.add(TripMember(trip_id=trip.id, user_id=owner, role="owner"))
            trip_id = trip.id
        else:
            owner = (await session.get(Trip, trip_id)).created_by
        photo_id = uuid4()
        photo = Photo(
            id=photo_id,
            trip_id=trip_id,
            uploaded_by=owner,
            s3_key=f"trips/{trip_id}/photos/{photo_id}/original",
            width=1,
            height=1,
            file_size_bytes=len(data),
            status="processing",
        )
        session.add(photo)
        await session.commit()
    storage.put(photo.s3_key, data, "image/jpeg")
    return photo


async def reload(sessions: async_sessionmaker[AsyncSession], photo_id: UUID) -> Photo:
    async with sessions() as session:
        return await session.get(Photo, photo_id)


async def test_processing_fills_in_the_photo_and_stores_a_thumbnail(
    session_factory: async_sessionmaker[AsyncSession], storage: MemoryStorage
) -> None:
    data = image_bytes(
        (40, 20),
        exif={0x0110: "iPhone 15", 0x9003: "2026:06:01 14:30:05", 0x9011: "+02:00"},
        gps={1: "N", 2: (48.0, 51.0, 30.0), 3: "E", 4: (2.0, 17.0, 40.2)},
    )
    photo = await stored_photo(session_factory, storage, data)

    await photo_processing.process_photo(session_factory, storage, photo.id)

    done = await reload(session_factory, photo.id)
    assert done.status == "ready"
    assert len(done.phash) == 16 and len(done.dhash) == 16
    assert done.taken_at == datetime(2026, 6, 1, 12, 30, 5, tzinfo=UTC)
    assert done.latitude == pytest.approx(48.858333, abs=1e-5)
    assert done.longitude == pytest.approx(2.2945, abs=1e-5)
    assert done.camera_model == "iPhone 15"
    assert done.thumbnail_s3_key == (
        f"trips/{photo.trip_id}/photos/{photo.id}/thumbnail.jpg"
    )
    assert storage.objects[done.thumbnail_s3_key][1] == "image/jpeg"


async def test_processing_twice_changes_nothing(
    session_factory: async_sessionmaker[AsyncSession], storage: MemoryStorage
) -> None:
    """Celery may deliver a job twice; the second run leaves the photo alone."""
    photo = await stored_photo(session_factory, storage, image_bytes())
    await photo_processing.process_photo(session_factory, storage, photo.id)
    storage.objects.pop(photo.s3_key)  # a second run would need the original

    await photo_processing.process_photo(session_factory, storage, photo.id)

    assert (await reload(session_factory, photo.id)).status == "ready"


async def test_photo_deleted_before_processing_is_skipped(
    session_factory: async_sessionmaker[AsyncSession], storage: MemoryStorage
) -> None:
    await photo_processing.process_photo(session_factory, storage, uuid4())


async def test_damaged_photo_is_marked_failed(
    session_factory: async_sessionmaker[AsyncSession], storage: MemoryStorage
) -> None:
    data = image_bytes((400, 200))
    photo = await stored_photo(session_factory, storage, data[: len(data) // 2])

    with pytest.raises(photo_processing.UnreadablePhoto):
        await photo_processing.process_photo(session_factory, storage, photo.id)

    assert (await reload(session_factory, photo.id)).status == "failed"


async def test_mark_failed_leaves_a_ready_photo_ready(
    session_factory: async_sessionmaker[AsyncSession], storage: MemoryStorage
) -> None:
    photo = await stored_photo(session_factory, storage, image_bytes())
    await photo_processing.process_photo(session_factory, storage, photo.id)

    await photo_processing.mark_failed(session_factory, photo.id)

    assert (await reload(session_factory, photo.id)).status == "ready"


class Calls:
    def __init__(self) -> None:
        self.runs = 0
        self.failed: list[str] = []


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    record = Calls()

    async def failed(photo_id: str) -> None:
        record.failed.append(photo_id)

    monkeypatch.setattr(photo_tasks, "_mark_failed", failed)
    return record


def test_job_retries_storage_trouble_then_marks_failed(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def outage(photo_id: str) -> None:
        calls.runs += 1
        raise ConnectionError("storage down")

    monkeypatch.setattr(photo_tasks, "_process", outage)

    result = photo_tasks.process_photo.apply(args=["p-1"])

    assert result.failed()
    assert calls.runs == photo_tasks.process_photo.max_retries + 1
    assert calls.failed == ["p-1"]


def test_job_does_not_retry_a_damaged_photo(
    calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def damaged(photo_id: str) -> None:
        calls.runs += 1
        raise photo_processing.UnreadablePhoto("bad")

    monkeypatch.setattr(photo_tasks, "_process", damaged)

    photo_tasks.process_photo.apply(args=["p-1"])

    assert calls.runs == 1
    assert calls.failed == []  # process_photo already marked it


def test_job_succeeds_quietly(calls: Calls, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fine(photo_id: str) -> None:
        calls.runs += 1

    monkeypatch.setattr(photo_tasks, "_process", fine)

    assert photo_tasks.process_photo.apply(args=["p-1"]).successful()
    assert calls.failed == []


def test_job_is_registered_under_the_name_the_api_sends() -> None:
    from app.services.photo_jobs import PROCESS_PHOTO
    from app.tasks import celery_app

    assert PROCESS_PHOTO in celery_app.tasks
