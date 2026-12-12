"""TASK-7: duplicate scoring and grouping within an album."""

import asyncio
import os
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from conftest import MemoryStorage, add_users, image_bytes
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import DuplicateGroup, Photo, Trip, TripMember
from app.services import duplicates, photo_processing
from app.services.duplicates import Signals, similarity

T0 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
ZERO = "0" * 16


def flip(bits: int, start: int = 0) -> str:
    """A 64-bit hash differing from ZERO in `bits` bits, from bit `start`."""
    return f"{((1 << bits) - 1) << start:016x}"


def signals(
    phash: str = ZERO,
    dhash: str = ZERO,
    taken_at: datetime | None = None,
    place: tuple[float, float] | None = None,
) -> Signals:
    lat, lon = place or (None, None)
    return Signals(phash, dhash, taken_at, lat, lon)


# --- Scoring -------------------------------------------------------------------


def test_identical_photos_score_one() -> None:
    a = signals(taken_at=T0, place=(48.0, 2.0))

    assert similarity(a, a) == pytest.approx(1.0)


def test_picture_only_score_is_weighted_hash_similarity() -> None:
    """pHash 8 bits apart (0.875), dHash 16 apart (0.75): (0.4·0.875+0.3·0.75)/0.7."""
    a, b = signals(), signals(phash=flip(8), dhash=flip(16))

    assert similarity(a, b) == pytest.approx((0.4 * 0.875 + 0.3 * 0.75) / 0.7)


def test_time_counts_only_when_both_photos_have_it() -> None:
    a, b = signals(phash=flip(8)), signals(taken_at=T0)

    assert similarity(a, b) == pytest.approx((0.4 * 0.875 + 0.3) / 0.7)


def test_time_closeness_fades_over_five_minutes() -> None:
    a = signals(taken_at=T0)
    half = signals(taken_at=T0 + timedelta(seconds=150))
    far = signals(taken_at=T0 - timedelta(minutes=7))

    assert similarity(a, half) == pytest.approx((0.7 + 0.2 * 0.5) / 0.9)
    assert similarity(a, far) == pytest.approx(0.7 / 0.9)


def test_place_closeness_fades_over_100_metres() -> None:
    # 0.0004497° of latitude is about 50 m.
    a, b = signals(place=(48.0, 2.0)), signals(place=(48.0004497, 2.0))

    assert similarity(a, b) == pytest.approx((0.7 + 0.1 * 0.5) / 0.8, abs=1e-3)


def test_place_counts_only_when_both_photos_have_it() -> None:
    a, b = signals(place=(48.0, 2.0)), signals(dhash=flip(64))

    assert similarity(a, b) == pytest.approx(0.4 / 0.7)


def test_threshold_is_strictly_above_085() -> None:
    assert duplicates.is_duplicate(0.8500001)
    assert not duplicates.is_duplicate(0.85)


# --- Grouping in an album ------------------------------------------------------

pytestmark_db = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)


async def album(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    [owner] = await add_users(sessions, f"u{uuid4().hex[:8]}")
    async with sessions() as session:
        trip = Trip(
            name="Trip",
            date_start=date(2026, 6, 1),
            date_end=date(2026, 6, 2),
            created_by=owner,
        )
        session.add(trip)
        await session.flush()
        session.add(TripMember(trip_id=trip.id, user_id=owner, role="owner"))
        await session.commit()
        return trip.id


async def ready_photo(
    sessions: async_sessionmaker[AsyncSession],
    trip_id: UUID,
    phash: str,
    dhash: str = ZERO,
    status: str = "ready",
) -> UUID:
    """A processed photo with chosen fingerprints, grouped as the code decides."""
    async with sessions() as session:
        trip = await session.get(Trip, trip_id)
        photo = Photo(
            trip_id=trip_id,
            uploaded_by=trip.created_by,
            s3_key=f"k/{uuid4()}",
            thumbnail_s3_key=f"t/{uuid4()}",
            phash=phash,
            dhash=dhash,
            width=1,
            height=1,
            file_size_bytes=1,
            status=status,
        )
        session.add(photo)
        await session.flush()
        if status == "ready":
            await duplicates.lock_album(session, trip_id)
            await duplicates.assign_group(session, photo)
        await session.commit()
        return photo.id


async def groups(sessions: async_sessionmaker[AsyncSession], trip_id: UUID) -> set:
    """{(photo_count, frozenset of photo ids)} for each group in the album."""
    async with sessions() as session:
        result = set()
        for group in await session.scalars(
            select(DuplicateGroup).where(DuplicateGroup.trip_id == trip_id)
        ):
            ids = await session.scalars(
                select(Photo.id).where(Photo.duplicate_group_id == group.id)
            )
            result.add((group.photo_count, frozenset(ids)))
        return result


@pytestmark_db
async def test_a_photo_with_no_match_has_no_group(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    trip_id = await album(session_factory)
    await ready_photo(session_factory, trip_id, ZERO)
    await ready_photo(session_factory, trip_id, flip(40))

    assert await groups(session_factory, trip_id) == set()


@pytestmark_db
async def test_matching_photos_form_a_group_and_later_ones_join_it(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    trip_id = await album(session_factory)
    a = await ready_photo(session_factory, trip_id, ZERO)
    b = await ready_photo(session_factory, trip_id, flip(2))
    assert await groups(session_factory, trip_id) == {(2, frozenset({a, b}))}

    c = await ready_photo(session_factory, trip_id, flip(3))

    assert await groups(session_factory, trip_id) == {(3, frozenset({a, b, c}))}


@pytestmark_db
async def test_a_photo_matching_two_groups_merges_them(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A≈A2 and B≈B2 are separate groups (A, B 20 bits apart); C is 10 from each."""
    trip_id = await album(session_factory)
    a = await ready_photo(session_factory, trip_id, ZERO)
    a2 = await ready_photo(session_factory, trip_id, flip(1, 60))
    b = await ready_photo(session_factory, trip_id, flip(20))
    b2 = await ready_photo(session_factory, trip_id, flip(21))
    assert len(await groups(session_factory, trip_id)) == 2

    c = await ready_photo(session_factory, trip_id, flip(10, 10))

    assert await groups(session_factory, trip_id) == {(5, frozenset({a, a2, b, b2, c}))}


@pytestmark_db
async def test_photos_still_processing_failed_or_in_other_albums_are_ignored(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    trip_id, other = await album(session_factory), await album(session_factory)
    await ready_photo(session_factory, trip_id, ZERO, status="processing")
    await ready_photo(session_factory, trip_id, ZERO, status="failed")
    await ready_photo(session_factory, other, ZERO)

    await ready_photo(session_factory, trip_id, ZERO)

    assert await groups(session_factory, trip_id) == set()
    assert await groups(session_factory, other) == set()


@pytestmark_db
async def test_processing_groups_two_copies_of_the_same_photo(
    session_factory: async_sessionmaker[AsyncSession], storage: MemoryStorage
) -> None:
    """End to end, and at the same moment: the album lock keeps them together."""
    trip_id = await album(session_factory)
    data = image_bytes((64, 48), color=(10, 200, 30))
    ids = [await uploaded(session_factory, storage, trip_id, data) for _ in range(2)]

    await asyncio.gather(
        *(photo_processing.process_photo(session_factory, storage, i) for i in ids)
    )

    assert await groups(session_factory, trip_id) == {(2, frozenset(ids))}


async def uploaded(
    sessions: async_sessionmaker[AsyncSession],
    storage: MemoryStorage,
    trip_id: UUID,
    data: bytes,
) -> UUID:
    async with sessions() as session:
        trip = await session.get(Trip, trip_id)
        photo = Photo(
            trip_id=trip_id,
            uploaded_by=trip.created_by,
            s3_key=f"trips/{trip_id}/photos/{uuid4()}/original",
            width=1,
            height=1,
            file_size_bytes=len(data),
        )
        session.add(photo)
        await session.commit()
    storage.put(photo.s3_key, data, "image/jpeg")
    return photo.id


@pytestmark_db
async def test_group_count_matches_members(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    trip_id = await album(session_factory)
    for bits in range(4):
        await ready_photo(session_factory, trip_id, flip(bits))

    async with session_factory() as session:
        [(count, members)] = (
            await session.execute(
                select(DuplicateGroup.photo_count, func.count(Photo.id))
                .join(Photo, Photo.duplicate_group_id == DuplicateGroup.id)
                .group_by(DuplicateGroup.id)
            )
        ).all()
    assert count == members == 4
