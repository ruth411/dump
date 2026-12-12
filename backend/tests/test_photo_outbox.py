"""TASK-87: photo jobs survive a broker outage or a crash after commit.

Work owed is saved with the change it belongs to: a photo still processing,
or a storage clean-up row holding the keys to delete. A sweep every minute
sends whatever was never sent, or was sent long ago and still isn't done.
"""

import os
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from conftest import MemoryStorage, RecordedJobs, add_users, cleanup_keys, image_bytes
from conftest import auth_headers as headers
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Photo, StorageCleanup
from app.services import photo_outbox, photo_processing
from app.tasks import photos as photo_tasks

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)
TRIP = {"name": "Road trip", "date_start": "2026-06-01", "date_end": "2026-06-03"}


def later(minutes: float) -> datetime:
    return datetime.now(UTC) + timedelta(minutes=minutes)


async def album(api: httpx.AsyncClient, owner: UUID) -> str:
    response = await api.post("/api/v1/trips", json=TRIP, headers=headers(owner))
    return response.json()["id"]


async def upload(
    api: httpx.AsyncClient, owner: UUID, trip_id: str, *colors: int
) -> list:
    files = [
        ("files", (f"{c}.jpg", image_bytes(color=(c, 0, 0)), "image/jpeg"))
        for c in colors
    ]
    reply = await api.post(
        f"/api/v1/trips/{trip_id}/photos", files=files, headers=headers(owner)
    )
    assert reply.status_code == 200, reply.text
    return reply.json()["results"]


async def sweep(
    sessions: async_sessionmaker[AsyncSession], jobs: RecordedJobs, now: datetime
) -> None:
    async with sessions() as session:
        await photo_outbox.sweep(session, jobs, now)


async def photo(sessions: async_sessionmaker[AsyncSession], photo_id: UUID) -> Photo:
    async with sessions() as session:
        return await session.get(Photo, photo_id)


# --- Processing ----------------------------------------------------------------


async def test_upload_while_the_broker_is_down_is_processed_later(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    jobs: RecordedJobs,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await album(api, owner)
    jobs.broken = True

    [result] = await upload(api, owner, trip_id, 1)

    assert result["outcome"] == "accepted"
    photo_id = UUID(result["photo"]["id"])
    assert (await photo(session_factory, photo_id)).queued_at is None

    # A retry of the upload finds it, and still sends nothing...
    [again] = await upload(api, owner, trip_id, 1)
    assert again["outcome"] == "already_uploaded"
    assert jobs.processed == []

    # ...but once the broker is back, the sweep sends it.
    jobs.broken = False
    await sweep(session_factory, jobs, later(2))
    assert jobs.processed == [photo_id]
    assert (await photo(session_factory, photo_id)).queued_at is not None

    await photo_processing.process_photo(session_factory, storage, photo_id)
    assert (await photo(session_factory, photo_id)).status == "ready"


async def test_a_partly_sent_batch_is_finished_by_the_sweep(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    jobs: RecordedJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await album(api, owner)
    real = jobs.process
    sent = 0

    def second_fails(photo_id: UUID) -> None:
        nonlocal sent
        sent += 1
        if sent == 2:
            raise ConnectionError("broker down")
        real(photo_id)

    monkeypatch.setattr(jobs, "process", second_fails)
    first, second = await upload(api, owner, trip_id, 1, 2)
    monkeypatch.setattr(jobs, "process", real)
    assert jobs.processed == [UUID(first["photo"]["id"])]

    await sweep(session_factory, jobs, later(2))

    assert jobs.processed == [UUID(first["photo"]["id"]), UUID(second["photo"]["id"])]


async def test_a_sent_photo_is_sent_again_only_if_it_stalls(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    jobs: RecordedJobs,
) -> None:
    """Sent, but still processing 20 minutes later: the job was lost."""
    [owner] = await add_users(session_factory, "owner")
    trip_id = await album(api, owner)
    [result] = await upload(api, owner, trip_id, 1)
    photo_id = UUID(result["photo"]["id"])

    await sweep(session_factory, jobs, later(5))
    assert jobs.processed == [photo_id]

    await sweep(session_factory, jobs, later(21))
    assert jobs.processed == [photo_id, photo_id]


async def test_just_uploaded_photos_are_left_to_the_upload_itself(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    jobs: RecordedJobs,
) -> None:
    """Within a minute of upload, the API may still be sending it."""
    [owner] = await add_users(session_factory, "owner")
    trip_id = await album(api, owner)
    jobs.broken = True
    await upload(api, owner, trip_id, 1)
    jobs.broken = False

    await sweep(session_factory, jobs, datetime.now(UTC))

    assert jobs.processed == []


async def test_finished_photos_are_never_sent_again(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    jobs: RecordedJobs,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await album(api, owner)
    [result] = await upload(api, owner, trip_id, 1)
    await photo_processing.process_photo(
        session_factory, storage, UUID(result["photo"]["id"])
    )

    await sweep(session_factory, jobs, later(60))

    assert len(jobs.processed) == 1  # only the upload's own


async def test_a_sweep_stops_when_the_broker_fails_and_loses_nothing(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    jobs: RecordedJobs,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await album(api, owner)
    jobs.broken = True
    await upload(api, owner, trip_id, 1, 2)

    await sweep(session_factory, jobs, later(2))  # broker still down
    jobs.broken = False
    await sweep(session_factory, jobs, later(3))

    assert len(jobs.processed) == 2


# --- Deleting an album's files ---------------------------------------------------


async def test_album_deleted_while_the_broker_is_down_still_loses_its_files(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    jobs: RecordedJobs,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await album(api, owner)
    await upload(api, owner, trip_id, 1, 2)
    jobs.broken = True

    response = await api.delete(f"/api/v1/trips/{trip_id}", headers=headers(owner))

    assert response.status_code == 204
    assert jobs.cleanups == []
    assert set(storage.objects) <= await cleanup_keys(session_factory)

    jobs.broken = False
    await sweep(session_factory, jobs, later(2))
    [cleanup_id] = jobs.cleanups
    await photo_outbox.run_cleanup(session_factory, storage, cleanup_id)

    assert storage.objects == {}
    assert await cleanup_keys(session_factory) == set()


async def test_a_failed_clean_up_keeps_its_keys_and_is_sent_again(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    jobs: RecordedJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await album(api, owner)
    await upload(api, owner, trip_id, 1)
    await api.delete(f"/api/v1/trips/{trip_id}", headers=headers(owner))
    [cleanup_id] = jobs.cleanups

    def outage(keys: list[str]) -> None:
        raise ConnectionError("storage down")

    monkeypatch.setattr(storage, "delete", outage)
    with pytest.raises(ConnectionError):
        await photo_outbox.run_cleanup(session_factory, storage, cleanup_id)
    assert await cleanup_keys(session_factory) != set()

    await sweep(session_factory, jobs, later(5))
    assert jobs.cleanups == [cleanup_id]  # sent recently: not yet
    await sweep(session_factory, jobs, later(11))
    assert jobs.cleanups == [cleanup_id, cleanup_id]


async def test_a_finished_clean_up_is_gone_and_running_it_again_is_harmless(
    session_factory: async_sessionmaker[AsyncSession], storage: MemoryStorage
) -> None:
    storage.put("a", b"x", "image/jpeg")
    async with session_factory() as session:
        row = StorageCleanup(keys=["a", "never-made"], due_at=datetime.now(UTC))
        session.add(row)
        await session.commit()

    await photo_outbox.run_cleanup(session_factory, storage, row.id)
    await photo_outbox.run_cleanup(session_factory, storage, row.id)

    assert storage.objects == {}
    async with session_factory() as session:
        assert list(await session.scalars(select(StorageCleanup))) == []


# --- Worker wiring --------------------------------------------------------------


def test_the_sweep_runs_every_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.tasks import celery_app

    entry = celery_app.conf.beat_schedule["send-pending-photo-jobs"]
    assert entry["task"] == photo_tasks.send_pending_photo_jobs.name
    assert entry["schedule"] == 60
    assert entry["task"] in celery_app.tasks


def test_clean_up_job_is_registered_under_the_name_the_api_sends() -> None:
    from app.services.photo_jobs import DELETE_PHOTO_FILES
    from app.tasks import celery_app

    assert DELETE_PHOTO_FILES in celery_app.tasks
