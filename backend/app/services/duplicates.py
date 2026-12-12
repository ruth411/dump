"""Duplicate detection within an album (TASK-7; dump.md section 9).

Score = weighted average of the signals both photos have (decided 2026-12-11):
pHash 0.4, dHash 0.3, time taken 0.2, place 0.1. Above 0.85 is a duplicate.
"""

import math
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DuplicateGroup, Photo

PHASH_WEIGHT, DHASH_WEIGHT, TIME_WEIGHT, PLACE_WEIGHT = 0.4, 0.3, 0.2, 0.1
THRESHOLD = 0.85
HASH_BITS = 64
# Closeness falls linearly to zero at these distances (our call, 2026-12-11).
TIME_SCALE_SECONDS = 5 * 60
PLACE_SCALE_METRES = 100.0
EARTH_RADIUS_METRES = 6_371_000.0


@dataclass(frozen=True)
class Signals:
    phash: str
    dhash: str
    taken_at: datetime | None
    latitude: float | None
    longitude: float | None


def similarity(a: Signals, b: Signals) -> float:
    parts = [
        (PHASH_WEIGHT, 1 - _hamming(a.phash, b.phash) / HASH_BITS),
        (DHASH_WEIGHT, 1 - _hamming(a.dhash, b.dhash) / HASH_BITS),
    ]
    if a.taken_at is not None and b.taken_at is not None:
        seconds = abs((a.taken_at - b.taken_at).total_seconds())
        parts.append((TIME_WEIGHT, 1 - min(seconds / TIME_SCALE_SECONDS, 1)))
    if _has_place(a) and _has_place(b):
        metres = _distance(a, b)
        parts.append((PLACE_WEIGHT, 1 - min(metres / PLACE_SCALE_METRES, 1)))
    return sum(w * s for w, s in parts) / sum(w for w, _ in parts)


def is_duplicate(score: float) -> bool:
    return score > THRESHOLD


def _hamming(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def _has_place(s: Signals) -> bool:
    return s.latitude is not None and s.longitude is not None


def _distance(a: Signals, b: Signals) -> float:
    """Great-circle distance in metres (haversine)."""
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    dlat = lat2 - lat1
    dlon = math.radians(b.longitude - a.longitude)
    h = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_METRES * math.asin(min(1.0, math.sqrt(h)))


def signals(photo: Photo) -> Signals:
    return Signals(
        photo.phash, photo.dhash, photo.taken_at, photo.latitude, photo.longitude
    )


async def lock_album(session: AsyncSession, trip_id: UUID) -> None:
    """One photo at a time per album is grouped, until the transaction ends.

    Without it, two copies finished at the same moment wouldn't see each other.
    An advisory lock, so uploads and album edits aren't held up.
    """
    key = int.from_bytes(trip_id.bytes[:8], "big", signed=True)
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


async def assign_group(session: AsyncSession, photo: Photo) -> None:
    """Put a ready photo with its duplicates; call under lock_album.

    It joins its matches' group; matches in different groups are merged into
    one; matches in no group start a new one with it.
    """
    others = await session.scalars(
        select(Photo).where(
            Photo.trip_id == photo.trip_id,
            Photo.id != photo.id,
            Photo.status == "ready",
        )
    )
    mine = signals(photo)
    matches = [o for o in others if is_duplicate(similarity(mine, signals(o)))]
    if not matches:
        return
    existing = sorted({m.duplicate_group_id for m in matches} - {None}, key=str)
    if existing:
        target, merged = existing[0], existing[1:]
    else:
        group = DuplicateGroup(trip_id=photo.trip_id)
        session.add(group)
        await session.flush()
        target, merged = group.id, []
    if merged:
        await session.execute(
            update(Photo)
            .where(Photo.duplicate_group_id.in_(merged))
            .values(duplicate_group_id=target)
        )
        await session.execute(
            delete(DuplicateGroup).where(DuplicateGroup.id.in_(merged))
        )
    ids = [photo.id] + [m.id for m in matches]
    await session.execute(
        update(Photo).where(Photo.id.in_(ids)).values(duplicate_group_id=target)
    )
    count = select(func.count(Photo.id)).where(Photo.duplicate_group_id == target)
    await session.execute(
        update(DuplicateGroup)
        .where(DuplicateGroup.id == target)
        .values(photo_count=count.scalar_subquery())
    )
