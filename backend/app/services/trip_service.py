"""Albums (trips): members see them; only the owner manages them."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Select, delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    DuplicateGroup,
    FaceCluster,
    FaceDetection,
    Photo,
    Trip,
    TripMember,
    User,
)
from app.schemas.trips import TripCreate, TripUpdate
from app.services import photo_outbox
from app.services.friend_service import are_friends
from app.services.storage_keys import thumbnail_key


async def create_trip(session: AsyncSession, user_id: UUID, body: TripCreate) -> Trip:
    """Create the trip and its owner membership in one transaction."""
    trip = Trip(**body.model_dump(), created_by=user_id)
    session.add(trip)
    await session.flush()
    session.add(TripMember(trip_id=trip.id, user_id=user_id, role="owner"))
    await session.commit()
    await session.refresh(trip)
    return trip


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


async def get_trip(
    session: AsyncSession, trip_id: UUID, user_id: UUID, *, lock: bool = False
) -> Trip:
    """Hide trip existence from people who are not members.

    lock: hold the album row until commit, so changes to one album happen one
    at a time and each sees the last one's result (TASK-74).
    """
    query = (
        select(Trip)
        .join(TripMember, TripMember.trip_id == Trip.id)
        .where(Trip.id == trip_id, TripMember.user_id == user_id)
    )
    if lock:
        query = query.with_for_update(of=Trip)
    trip = await session.scalar(query)
    if trip is None:
        raise HTTPException(404, "Trip not found")
    return trip


async def get_owned_trip(session: AsyncSession, trip_id: UUID, user_id: UUID) -> Trip:
    """404 for non-members, 403 for members who are not the owner.

    trips.created_by is the single source of truth for ownership. The album
    row stays locked until commit; every owner action changes the album.
    """
    trip = await get_trip(session, trip_id, user_id, lock=True)
    if trip.created_by != user_id:
        raise HTTPException(403, "Only the album owner can do this")
    return trip


async def update_trip(
    session: AsyncSession,
    trip_id: UUID,
    user_id: UUID,
    body: TripUpdate,
) -> Trip:
    """Only the owner can edit; only the fields sent change (TASK-58)."""
    trip = await get_owned_trip(session, trip_id, user_id)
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


async def add_member(
    session: AsyncSession, trip_id: UUID, owner_id: UUID, user_id: UUID
) -> tuple[RowMapping, bool]:
    """The owner adds a friend; no acceptance step. (member, newly added).

    Adding someone who is already a member changes nothing.
    """
    await get_owned_trip(session, trip_id, owner_id)
    created = False
    if await _member(session, trip_id, user_id) is None:
        if not await are_friends(session, owner_id, user_id):
            raise HTTPException(422, "Only your friends can be added")
        inserted = await session.scalar(
            insert(TripMember)
            .values(trip_id=trip_id, user_id=user_id, role="member")
            .on_conflict_do_nothing(constraint="uq_trip_members_trip_id_user_id")
            .returning(TripMember.id)
        )
        await session.commit()
        created = inserted is not None
    member = await _member(session, trip_id, user_id)
    if member is None:  # removed again by a simultaneous request
        raise HTTPException(409, "Membership changed; please retry")
    return member, created


async def remove_member(
    session: AsyncSession, trip_id: UUID, owner_id: UUID, user_id: UUID
) -> None:
    """The owner removes a member, who loses access; their photos stay."""
    trip = await get_owned_trip(session, trip_id, owner_id)
    if user_id == trip.created_by:
        raise HTTPException(422, "The owner can't be removed")
    gone = await session.scalar(
        delete(TripMember)
        .where(TripMember.trip_id == trip_id, TripMember.user_id == user_id)
        .returning(TripMember.id)
    )
    await session.commit()
    if gone is None:
        raise HTTPException(404, "Not a member of this album")


async def leave_trip(session: AsyncSession, trip_id: UUID, user_id: UUID) -> None:
    """A member leaves and loses access. Their photos and face tags stay.

    User decision (TASK-56): the owner can't leave, only delete the album.
    """
    trip = await get_trip(session, trip_id, user_id, lock=True)
    if trip.created_by == user_id:
        raise HTTPException(422, "The owner can't leave; delete the album instead")
    await session.execute(
        delete(TripMember).where(
            TripMember.trip_id == trip_id, TripMember.user_id == user_id
        )
    )
    await session.commit()


async def delete_trip(
    session: AsyncSession, trip_id: UUID, owner_id: UUID
) -> UUID | None:
    """The owner deletes the album and everything in it, whoever uploaded it.

    Its stored files are saved as a storage clean-up in the same transaction
    (TASK-87), so they are deleted even if sending the job fails. Returns that
    clean-up's id, or None for an album with no photos.
    """
    # Locked: no one is added or edits it while it is being deleted.
    await get_owned_trip(session, trip_id, owner_id)
    # Every photo's thumbnail address, made or not: one may be saved by a
    # worker while this runs, after its key was read here (TASK-89).
    stored = await session.execute(
        select(Photo.id, Photo.s3_key).where(Photo.trip_id == trip_id)
    )
    keys = [
        key
        for photo_id, original in stored
        for key in (original, thumbnail_key(trip_id, photo_id))
    ]
    photo_ids = select(Photo.id).where(Photo.trip_id == trip_id).scalar_subquery()
    # Break the reference cycles first, then delete from the leaves inward.
    await session.execute(
        update(Trip).where(Trip.id == trip_id).values(cover_photo_id=None)
    )
    await session.execute(
        update(DuplicateGroup)
        .where(DuplicateGroup.trip_id == trip_id)
        .values(best_photo_id=None)
    )
    await session.execute(
        update(FaceDetection)
        .where(FaceDetection.photo_id.in_(photo_ids))
        .values(cluster_id=None)
    )
    await session.execute(delete(FaceCluster).where(FaceCluster.trip_id == trip_id))
    await session.execute(
        delete(FaceDetection).where(FaceDetection.photo_id.in_(photo_ids))
    )
    await session.execute(delete(Photo).where(Photo.trip_id == trip_id))
    await session.execute(
        delete(DuplicateGroup).where(DuplicateGroup.trip_id == trip_id)
    )
    await session.execute(delete(TripMember).where(TripMember.trip_id == trip_id))
    await session.execute(delete(Trip).where(Trip.id == trip_id))
    cleanup = photo_outbox.new_cleanup(keys) if keys else None
    if cleanup is not None:
        session.add(cleanup)
    await session.commit()
    return cleanup.id if cleanup is not None else None


async def list_members(
    session: AsyncSession,
    trip_id: UUID,
    user_id: UUID,
) -> list[RowMapping]:
    """Return public member profiles after checking access to the trip."""
    await get_trip(session, trip_id, user_id)
    result = await session.execute(_members(trip_id))
    return list(result.mappings().all())


async def _member(
    session: AsyncSession, trip_id: UUID, user_id: UUID
) -> RowMapping | None:
    result = await session.execute(
        _members(trip_id).where(TripMember.user_id == user_id)
    )
    return result.mappings().one_or_none()


def _members(trip_id: UUID) -> Select:
    return (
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
