"""TASK-73: deleting an album also deletes its stored photo files."""

import asyncio
import os
from uuid import UUID

import httpx
import pytest
from conftest import MemoryStorage, RecordedJobs, add_users, image_bytes
from conftest import auth_headers as headers
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services import duplicates, photo_processing
from app.tasks import photos as photo_tasks

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)
TRIP = {"name": "Road trip", "date_start": "2026-06-01", "date_end": "2026-06-03"}


async def album_with_photos(
    api: httpx.AsyncClient, owner: UUID, count: int
) -> tuple[str, list[str]]:
    response = await api.post("/api/v1/trips", json=TRIP, headers=headers(owner))
    trip_id = response.json()["id"]
    files = [
        ("files", (f"{i}.jpg", image_bytes(color=(i * 40, 0, 0)), "image/jpeg"))
        for i in range(count)
    ]
    if files:
        reply = await api.post(
            f"/api/v1/trips/{trip_id}/photos", files=files, headers=headers(owner)
        )
        ids = [r["photo"]["id"] for r in reply.json()["results"]]
    else:
        ids = []
    return trip_id, ids


async def test_deleting_an_album_queues_its_files_for_deletion(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    jobs: RecordedJobs,
) -> None:
    """Originals of every photo, and thumbnails of the processed ones."""
    [owner] = await add_users(session_factory, "owner")
    trip_id, [done, waiting] = await album_with_photos(api, owner, 2)
    await photo_processing.process_photo(session_factory, storage, UUID(done))
    stored = set(storage.objects)
    assert len(stored) == 3  # two originals, one thumbnail

    response = await api.delete(f"/api/v1/trips/{trip_id}", headers=headers(owner))

    assert response.status_code == 204
    [keys] = jobs.deleted
    # Plus the thumbnail the waiting photo may still get (TASK-89).
    later = f"trips/{trip_id}/photos/{waiting}/thumbnail.jpg"
    assert sorted(keys) == sorted(stored | {later})


async def test_an_empty_album_queues_nothing(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    jobs: RecordedJobs,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id, _ = await album_with_photos(api, owner, 0)

    await api.delete(f"/api/v1/trips/{trip_id}", headers=headers(owner))

    assert jobs.deleted == []


async def test_a_refused_delete_queues_nothing(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    jobs: RecordedJobs,
) -> None:
    owner, stranger = await add_users(session_factory, "owner", "stranger")
    trip_id, _ = await album_with_photos(api, owner, 1)

    response = await api.delete(f"/api/v1/trips/{trip_id}", headers=headers(stranger))

    assert response.status_code == 404
    assert jobs.deleted == []


async def test_thumbnail_made_after_the_album_is_gone_is_removed(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
) -> None:
    """A photo still processing when its album is deleted leaves no thumbnail."""
    [owner] = await add_users(session_factory, "owner")
    trip_id, [photo_id] = await album_with_photos(api, owner, 1)
    original = storage.get(f"trips/{trip_id}/photos/{photo_id}/original")
    await api.delete(f"/api/v1/trips/{trip_id}", headers=headers(owner))
    storage.put(f"trips/{trip_id}/photos/{photo_id}/original", original, "image/jpeg")

    await photo_processing.process_photo(session_factory, storage, UUID(photo_id))

    assert f"trips/{trip_id}/photos/{photo_id}/thumbnail.jpg" not in storage.objects


class FlakyStorage(MemoryStorage):
    def __init__(self, failures: int) -> None:
        super().__init__()
        self.failures = failures
        self.calls = 0

    def delete(self, keys: list[str]) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionError("storage down")
        super().delete(keys)


def test_file_deletion_job_retries_until_storage_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FlakyStorage(failures=2)
    store.put("a", b"x", "image/jpeg")
    monkeypatch.setattr(photo_tasks, "_storage", lambda: store)

    result = photo_tasks.delete_photo_files.apply(args=[["a", "b"]])

    assert result.successful()
    assert store.calls == 3
    assert store.objects == {}


def test_file_deletion_job_gives_up_after_its_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FlakyStorage(failures=1000)
    monkeypatch.setattr(photo_tasks, "_storage", lambda: store)

    result = photo_tasks.delete_photo_files.apply(args=[["a"]])

    assert result.failed()
    assert store.calls == photo_tasks.delete_photo_files.max_retries + 1


def test_file_deletion_job_is_registered_under_the_name_the_api_sends() -> None:
    from app.services.photo_jobs import DELETE_PHOTO_FILES
    from app.tasks import celery_app

    assert DELETE_PHOTO_FILES in celery_app.tasks


async def test_deleting_while_a_thumbnail_is_being_saved_still_lists_it(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    jobs: RecordedJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TASK-89: processing holds the photo; deletion reads keys meanwhile."""
    [owner] = await add_users(session_factory, "owner")
    trip_id, [photo_id] = await album_with_photos(api, owner, 1)
    holding, release = asyncio.Event(), asyncio.Event()
    real_assign = duplicates.assign_group

    async def paused(session: AsyncSession, photo: object) -> None:
        holding.set()  # the thumbnail is stored; its key not yet committed
        await release.wait()
        await real_assign(session, photo)

    monkeypatch.setattr(duplicates, "assign_group", paused)
    processing = asyncio.create_task(
        photo_processing.process_photo(session_factory, storage, UUID(photo_id))
    )
    await holding.wait()
    deleting = asyncio.create_task(
        api.delete(f"/api/v1/trips/{trip_id}", headers=headers(owner))
    )
    await asyncio.sleep(0.3)  # deletion has read the keys and waits on the photo
    release.set()
    await processing
    assert (await deleting).status_code == 204

    deleted = {key for batch in jobs.deleted for key in batch}
    assert f"trips/{trip_id}/photos/{photo_id}/thumbnail.jpg" in deleted
    assert f"trips/{trip_id}/photos/{photo_id}/original" in deleted
