"""TASK-6: members upload photos through the API in batches."""

import hashlib
import os
from uuid import UUID

import boto3
import httpx
import pytest
from conftest import MemoryStorage, RecordedJobs, add_users, image_bytes
from conftest import auth_headers as headers
from moto import mock_aws
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Photo
from app.services import photo_service
from app.services.storage import S3Storage

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)
TRIP = {"name": "Road trip", "date_start": "2026-06-01", "date_end": "2026-06-03"}


async def new_trip(api: httpx.AsyncClient, owner: UUID) -> str:
    response = await api.post("/api/v1/trips", json=TRIP, headers=headers(owner))
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def upload(
    api: httpx.AsyncClient,
    user: UUID,
    trip_id: str,
    *files: tuple[str, bytes, str],
) -> httpx.Response:
    return await api.post(
        f"/api/v1/trips/{trip_id}/photos",
        files=[("files", file) for file in files],
        headers=headers(user),
    )


async def photos(sessions: async_sessionmaker[AsyncSession]) -> list[Photo]:
    async with sessions() as session:
        return list(await session.scalars(select(Photo)))


async def test_member_uploads_a_photo(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    jobs: RecordedJobs,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await new_trip(api, owner)
    data = image_bytes((40, 20))

    response = await upload(api, owner, trip_id, ("a.jpg", data, "image/jpeg"))

    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert result["filename"] == "a.jpg"
    assert result["outcome"] == "accepted"
    assert result["error"] is None
    [photo] = await photos(session_factory)
    assert result["photo"] == {"id": str(photo.id), "status": "processing"}
    assert str(photo.trip_id) == trip_id
    assert photo.uploaded_by == owner
    assert (photo.width, photo.height) == (40, 20)
    assert photo.file_size_bytes == len(data)
    assert photo.content_sha256 == hashlib.sha256(data).hexdigest()
    assert photo.s3_key == f"trips/{trip_id}/photos/{photo.id}/original"
    assert photo.phash is None and photo.thumbnail_s3_key is None
    assert storage.objects[photo.s3_key] == (data, "image/jpeg")
    assert jobs.processed == [photo.id]


async def test_size_is_of_the_upright_photo(
    api: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """EXIF orientation 6 means the camera was turned: 40x20 shows as 20x40."""
    [owner] = await add_users(session_factory, "owner")
    trip_id = await new_trip(api, owner)
    data = image_bytes((40, 20), exif={0x0112: 6})

    response = await upload(api, owner, trip_id, ("a.jpg", data, "image/jpeg"))

    assert response.status_code == 200, response.text
    [photo] = await photos(session_factory)
    assert (photo.width, photo.height) == (20, 40)


async def test_png_and_heic_are_accepted(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await new_trip(api, owner)

    response = await upload(
        api,
        owner,
        trip_id,
        ("a.png", image_bytes(fmt="PNG"), "image/png"),
        ("b.heic", image_bytes(fmt="HEIF", color="blue"), "application/octet-stream"),
    )

    assert response.status_code == 200, response.text
    outcomes = [r["outcome"] for r in response.json()["results"]]
    assert outcomes == ["accepted", "accepted"]
    types = sorted(content_type for _, content_type in storage.objects.values())
    assert types == ["image/heic", "image/png"]


async def test_bad_files_are_rejected_and_good_ones_kept(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    jobs: RecordedJobs,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await new_trip(api, owner)

    response = await upload(
        api,
        owner,
        trip_id,
        ("notes.txt", b"not a photo", "image/jpeg"),
        ("anim.gif", image_bytes(fmt="GIF"), "image/gif"),
        ("ok.jpg", image_bytes(), "image/jpeg"),
    )

    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [r["outcome"] for r in results] == ["rejected", "rejected", "accepted"]
    assert results[0]["error"] == "Not a JPEG, PNG or HEIC photo"
    assert results[1]["error"] == "Not a JPEG, PNG or HEIC photo"
    assert results[0]["photo"] is None
    assert len(await photos(session_factory)) == 1
    assert len(storage.objects) == 1
    assert len(jobs.processed) == 1


async def test_too_large_file_is_rejected(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await new_trip(api, owner)
    data = image_bytes()
    monkeypatch.setattr(photo_service, "MAX_FILE_BYTES", len(data) - 1)

    response = await upload(api, owner, trip_id, ("a.jpg", data, "image/jpeg"))

    [result] = response.json()["results"]
    assert result["outcome"] == "rejected"
    assert result["error"] == "Larger than 50 MB"
    assert await photos(session_factory) == []


async def test_uploading_the_same_file_again_is_safe(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    jobs: RecordedJobs,
) -> None:
    """A retry after a lost reply gives back the same photo, not a copy."""
    [owner] = await add_users(session_factory, "owner")
    trip_id = await new_trip(api, owner)
    data = image_bytes()
    first = await upload(api, owner, trip_id, ("a.jpg", data, "image/jpeg"))

    again = await upload(
        api,
        owner,
        trip_id,
        ("a.jpg", data, "image/jpeg"),
        ("same-in-batch.jpg", data, "image/jpeg"),
    )

    photo = first.json()["results"][0]["photo"]
    assert [r["outcome"] for r in again.json()["results"]] == [
        "already_uploaded",
        "already_uploaded",
    ]
    assert [r["photo"] for r in again.json()["results"]] == [photo, photo]
    assert len(await photos(session_factory)) == 1
    assert len(jobs.processed) == 1


async def test_same_file_in_one_new_batch_is_stored_once(
    api: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await new_trip(api, owner)
    data = image_bytes()

    response = await upload(
        api,
        owner,
        trip_id,
        ("a.jpg", data, "image/jpeg"),
        ("b.jpg", data, "image/jpeg"),
    )

    results = response.json()["results"]
    assert [r["outcome"] for r in results] == ["accepted", "already_uploaded"]
    assert results[0]["photo"] == results[1]["photo"]
    assert len(await photos(session_factory)) == 1


async def test_two_members_uploading_the_same_file_both_keep_it(
    api: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Each person's copy is theirs; duplicate detection groups them later."""
    owner, friend = await add_users(session_factory, "owner", "friend")
    trip_id = await new_trip(api, owner)
    async with session_factory() as session:
        from app.models import TripMember

        session.add(TripMember(trip_id=UUID(trip_id), user_id=friend, role="member"))
        await session.commit()
    data = image_bytes()

    a = await upload(api, owner, trip_id, ("a.jpg", data, "image/jpeg"))
    b = await upload(api, friend, trip_id, ("a.jpg", data, "image/jpeg"))

    assert a.json()["results"][0]["outcome"] == "accepted"
    assert b.json()["results"][0]["outcome"] == "accepted"
    assert len(await photos(session_factory)) == 2


async def test_non_member_cannot_upload(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
) -> None:
    owner, stranger = await add_users(session_factory, "owner", "stranger")
    trip_id = await new_trip(api, owner)

    response = await upload(
        api, stranger, trip_id, ("a.jpg", image_bytes(), "image/jpeg")
    )

    assert response.status_code == 404
    assert storage.objects == {}


async def test_at_most_ten_files_per_request(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await new_trip(api, owner)
    files = [
        (f"{i}.jpg", image_bytes(color=(i, 0, 0)), "image/jpeg") for i in range(11)
    ]

    response = await upload(api, owner, trip_id, *files)

    assert response.status_code == 422
    assert response.json()["detail"] == "Send at most 10 photos at a time"
    assert storage.objects == {}


async def test_upload_needs_at_least_one_file(
    api: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    [owner] = await add_users(session_factory, "owner")
    trip_id = await new_trip(api, owner)

    response = await api.post(f"/api/v1/trips/{trip_id}/photos", headers=headers(owner))

    assert response.status_code == 422


@mock_aws
def test_s3_storage_encrypts_and_round_trips() -> None:
    client = boto3.client("s3", region_name="us-east-1")
    client.create_bucket(Bucket="dump-test")
    store = S3Storage(client, "dump-test")

    store.put("trips/t/photos/p/original", b"bytes", "image/jpeg")

    head = client.head_object(Bucket="dump-test", Key="trips/t/photos/p/original")
    assert head["ServerSideEncryption"] == "AES256"
    assert head["ContentType"] == "image/jpeg"
    assert store.get("trips/t/photos/p/original") == b"bytes"
    store.delete(["trips/t/photos/p/original", "missing"])
    assert client.list_objects_v2(Bucket="dump-test")["KeyCount"] == 0


@mock_aws
def test_s3_storage_deletes_more_than_a_thousand_keys() -> None:
    """S3 deletes at most 1,000 keys per call; an album can hold more."""
    client = boto3.client("s3", region_name="us-east-1")
    client.create_bucket(Bucket="dump-test")
    store = S3Storage(client, "dump-test")
    keys = [f"k/{i}" for i in range(1001)]
    for key in keys:
        client.put_object(Bucket="dump-test", Key=key, Body=b"x")

    store.delete(keys)

    assert client.list_objects_v2(Bucket="dump-test")["KeyCount"] == 0


@mock_aws
def test_ensure_bucket_creates_it_once() -> None:
    """Local setup: `python -m app.services.storage` makes the MinIO bucket."""
    client = boto3.client("s3", region_name="us-east-1")
    store = S3Storage(client, "dump-test")

    store.ensure_bucket()
    store.ensure_bucket()

    names = [b["Name"] for b in client.list_buckets()["Buckets"]]
    assert names == ["dump-test"]
