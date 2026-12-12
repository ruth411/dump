"""TASK-88: a failed upload never leaves an original nobody can find."""

import os
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from conftest import MemoryStorage, RecordedJobs, add_users, cleanup_keys, image_bytes
from conftest import auth_headers as headers
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Photo
from app.services import photo_outbox, photo_service

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)
TRIP = {"name": "Road trip", "date_start": "2026-06-01", "date_end": "2026-06-03"}
A, B = image_bytes(color=(10, 0, 0)), image_bytes(color=(0, 0, 200))


class LostReply(MemoryStorage):
    """Writes the second file, then fails as if the reply never came."""

    def __init__(self) -> None:
        super().__init__()
        self.puts = 0
        self.failing = True

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.puts += 1
        super().put(key, data, content_type)
        if self.failing and self.puts == 2:
            raise ConnectionError("reply lost")


async def send(api: httpx.AsyncClient, owner: UUID, trip_id: str) -> httpx.Response:
    return await api.post(
        f"/api/v1/trips/{trip_id}/photos",
        files=[
            ("files", ("a.jpg", A, "image/jpeg")),
            ("files", ("b.jpg", B, "image/jpeg")),
        ],
        headers=headers(owner),
    )


async def sweep_and_clean(
    sessions: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    jobs: RecordedJobs,
    minutes: float,
) -> None:
    """What the worker would do: send due jobs, then run every clean-up sent
    (by the API or by this sweep)."""
    async with sessions() as session:
        await photo_outbox.sweep(
            session, jobs, datetime.now(UTC) + timedelta(minutes=minutes)
        )
    for cleanup_id in jobs.cleanups:
        await photo_outbox.run_cleanup(sessions, storage, cleanup_id)
    jobs.cleanups.clear()


async def stored_keys(sessions: async_sessionmaker[AsyncSession]) -> set[str]:
    async with sessions() as session:
        return set(await session.scalars(select(Photo.s3_key)))


@pytest.fixture
def storage() -> LostReply:
    return LostReply()


async def test_second_file_failing_keeps_the_first_and_strands_nothing(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: LostReply,
    jobs: RecordedJobs,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = (
        await api.post("/api/v1/trips", json=TRIP, headers=headers(owner))
    ).json()["id"]

    first = await send(api, owner, trip_id)

    assert first.status_code == 503
    # The first file is a finished upload, owed its processing job.
    [kept] = await stored_keys(session_factory)
    assert len(jobs.processed) == 1
    # The second file's object exists, but is already listed for deletion.
    [stray] = set(storage.objects) - {kept}
    assert stray in await cleanup_keys(session_factory)

    storage.failing = False
    again = await send(api, owner, trip_id)
    assert [r["outcome"] for r in again.json()["results"]] == [
        "already_uploaded",
        "accepted",
    ]

    await sweep_and_clean(session_factory, storage, jobs, minutes=2)
    assert set(storage.objects) == await stored_keys(session_factory)

    await api.delete(f"/api/v1/trips/{trip_id}", headers=headers(owner))
    await sweep_and_clean(session_factory, storage, jobs, minutes=2)
    assert storage.objects == {}
    assert await cleanup_keys(session_factory) == set()


async def test_a_crash_after_storing_is_cleaned_up_later(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: LostReply,
    jobs: RecordedJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The API dies after writing the file but before saving its photo."""
    storage.failing = False
    [owner] = await add_users(session_factory, "owner")
    trip_id = (
        await api.post("/api/v1/trips", json=TRIP, headers=headers(owner))
    ).json()["id"]

    async def crash(*args: object, **kwargs: object) -> None:
        raise RuntimeError("process died")

    monkeypatch.setattr(photo_service, "_save_photo", crash)
    with pytest.raises(RuntimeError):
        await api.post(
            f"/api/v1/trips/{trip_id}/photos",
            files=[("files", ("a.jpg", A, "image/jpeg"))],
            headers=headers(owner),
        )
    assert len(storage.objects) == 1

    # Not while an upload might still be finishing...
    await sweep_and_clean(session_factory, storage, jobs, minutes=30)
    assert len(storage.objects) == 1
    # ...but once it can't be.
    await sweep_and_clean(session_factory, storage, jobs, minutes=61)
    assert storage.objects == {}


async def test_a_good_upload_leaves_no_clean_up_behind(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: LostReply,
) -> None:
    storage.failing = False
    [owner] = await add_users(session_factory, "owner")
    trip_id = (
        await api.post("/api/v1/trips", json=TRIP, headers=headers(owner))
    ).json()["id"]

    assert (await send(api, owner, trip_id)).status_code == 200

    assert await cleanup_keys(session_factory) == set()
