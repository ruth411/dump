"""Trip membership and owner-only trip management."""

import secrets
import string
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Photo, Trip, TripMember, User
from app.schemas.trips import TripCreate, TripUpdate


def generate_invite_code() -> str:
    """Generate an unpredictable code compatible with the database constraint."""
    return "".join(
        secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8)
    )


async def create_trip(session: AsyncSession, user_id: UUID, body: TripCreate) -> Trip:
    """Create the trip and its owner membership in one transaction."""
    for _ in range(5):
        trip = await session.scalar(
            insert(Trip)
            .values(
                **body.model_dump(),
                id=uuid4(),
                created_by=user_id,
                invite_code=generate_invite_code(),
            )
            .on_conflict_do_nothing(index_elements=[func.lower(Trip.invite_code)])
            .returning(Trip)
        )
        if trip is not None:
            session.add(TripMember(trip_id=trip.id, user_id=user_id, role="owner"))
            await session.commit()
            return trip
    raise HTTPException(503, "Could not generate an invite code; please retry")


async def list_trips(session: AsyncSession, user_id: UUID) -> list[Trip]:
    """List only trips this user belongs to, newest first."""
    return list(
        (
            await session.scalars(
                select(Trip)
                .join(TripMember, TripMember.trip_id == Trip.id)
                .where(TripMember.user_id == user_id)
                .order_by(Trip.created_at.desc(), Trip.id.desc())
            )
        ).all()
    )


async def get_trip(session: AsyncSession, trip_id: UUID, user_id: UUID) -> Trip:
    """Hide trip existence from people who are not members."""
    trip = await session.scalar(
        select(Trip)
        .join(TripMember, TripMember.trip_id == Trip.id)
        .where(Trip.id == trip_id, TripMember.user_id == user_id)
    )
    if trip is None:
        raise HTTPException(404, "Trip not found")
    return trip


async def update_trip(
    session: AsyncSession,
    trip_id: UUID,
    user_id: UUID,
    body: TripUpdate,
) -> Trip:
    """Only the owner can edit; only the fields sent change (TASK-58)."""
    trip = await get_trip(session, trip_id, user_id)
    if trip.created_by != user_id:
        raise HTTPException(403, "Only the trip owner can update this trip")
    changes = body.model_dump(exclude_unset=True)
    start = changes.get("date_start", trip.date_start)
    end = changes.get("date_end", trip.date_end)
    if end < start:
        raise HTTPException(422, "End date must be on or after start date")
    if body.cover_photo_id is not None:
        photo = await session.scalar(
            select(Photo.id).where(
                Photo.id == body.cover_photo_id,
                Photo.trip_id == trip_id,
            )
        )
        if photo is None:
            raise HTTPException(422, "Cover photo must belong to this trip")
    for key, value in changes.items():
        setattr(trip, key, value)
    await session.commit()
    return trip


async def join_trip(
    session: AsyncSession,
    trip_id: UUID,
    user_id: UUID,
    invite_code: str,
) -> Trip:
    """Match the invite and add one membership, including concurrent retries."""
    trip = await session.scalar(
        select(Trip)
        .where(
            Trip.id == trip_id,
            func.lower(Trip.invite_code) == invite_code.lower(),
        )
        .with_for_update()
    )
    if trip is None:
        raise HTTPException(404, "Trip or invite not found")
    await session.execute(
        insert(TripMember)
        .values(
            trip_id=trip_id,
            user_id=user_id,
            role="member",
        )
        .on_conflict_do_nothing(constraint="uq_trip_members_trip_id_user_id")
    )
    await session.commit()
    return trip


async def list_members(
    session: AsyncSession,
    trip_id: UUID,
    user_id: UUID,
) -> list[RowMapping]:
    """Return public member profiles after checking access to the trip."""
    await get_trip(session, trip_id, user_id)
    result = await session.execute(
        select(
            TripMember.user_id,
            User.dump_id,
            User.display_name,
            User.avatar_url,
            TripMember.role,
            TripMember.joined_at,
        )
        .join(User, User.id == TripMember.user_id)
        .where(TripMember.trip_id == trip_id)
        .order_by(TripMember.joined_at, TripMember.user_id)
    )
    return list(result.mappings().all())
