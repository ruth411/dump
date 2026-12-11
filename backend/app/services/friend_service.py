"""Friend requests by Dump ID, and friendships (TASK-61)."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import ColumnElement, and_, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Friendship, User
from app.services.user_service import find_by_dump_id

PENDING = "pending"
ACCEPTED = "accepted"


class NoSuchUser(Exception):
    """No one has that Dump ID."""


class CannotAddSelf(Exception):
    """A person can't send themselves a friend request."""


class NotFound(Exception):
    """No such request or friendship that this person may act on."""


@dataclass(frozen=True)
class SentRequest:
    friendship: Friendship
    created: bool


async def send_request(session: AsyncSession, me: UUID, dump_id: str) -> SentRequest:
    """Ask someone by Dump ID. If they already asked me, this accepts theirs.

    Repeating a request, or asking an existing friend, returns the existing row.
    """
    target = await find_by_dump_id(session, dump_id)
    if target is None:
        raise NoSuchUser
    # A plain UUID: rollback expires ORM attributes, and reading an expired
    # one would need database IO outside an await (TASK-78).
    other = target.id
    if other == me:
        raise CannotAddSelf
    try:
        return await _send_once(session, me, other)
    except IntegrityError:
        # They asked me at the same moment; their row is committed, so the
        # second pass finds it and accepts it.
        await session.rollback()
        return await _send_once(session, me, other)


async def _send_once(session: AsyncSession, me: UUID, other: UUID) -> SentRequest:
    existing = await _existing(session, me, other)
    if existing is None:
        row = Friendship(requester_id=me, addressee_id=other, status=PENDING)
        session.add(row)
        await session.commit()
        return SentRequest(await _loaded(session, row.id), created=True)
    if existing.status == PENDING and existing.addressee_id == me:
        _accept(existing)
    await session.commit()
    return SentRequest(await _loaded(session, existing.id), created=False)


async def _existing(session: AsyncSession, me: UUID, other: UUID) -> Friendship | None:
    """The pair's row, locked; None if neither has asked yet."""
    return await session.scalar(
        select(Friendship).where(_pair(me, other)).with_for_update()
    )


async def list_requests(
    session: AsyncSession, me: UUID
) -> tuple[list[Friendship], list[Friendship]]:
    """Pending requests as (incoming, outgoing), oldest first."""
    rows = await session.scalars(
        select(Friendship)
        .where(
            Friendship.status == PENDING,
            or_(Friendship.addressee_id == me, Friendship.requester_id == me),
        )
        .options(selectinload(Friendship.requester), selectinload(Friendship.addressee))
        .order_by(Friendship.created_at, Friendship.id)
    )
    requests = list(rows)
    incoming = [r for r in requests if r.addressee_id == me]
    outgoing = [r for r in requests if r.requester_id == me]
    return incoming, outgoing


async def accept(session: AsyncSession, me: UUID, request_id: UUID) -> Friendship:
    """Only the person asked may accept, and only while it is pending."""
    row = await session.scalar(
        select(Friendship)
        .where(
            Friendship.id == request_id,
            Friendship.addressee_id == me,
            Friendship.status == PENDING,
        )
        .with_for_update()
    )
    if row is None:
        await session.rollback()
        raise NotFound
    _accept(row)
    await session.commit()
    return await _loaded(session, row.id)


async def decline(session: AsyncSession, me: UUID, request_id: UUID) -> None:
    """The person asked says no; the row goes, so they can be asked again."""
    await _delete_pending(session, request_id, Friendship.addressee_id == me)


async def cancel(session: AsyncSession, me: UUID, request_id: UUID) -> None:
    """The person who asked takes it back."""
    await _delete_pending(session, request_id, Friendship.requester_id == me)


async def list_friends(session: AsyncSession, me: UUID) -> list[tuple[User, datetime]]:
    """(friend, friends since), sorted by Dump ID."""
    rows = await session.execute(
        select(User, Friendship.accepted_at)
        .join(
            Friendship,
            or_(
                and_(Friendship.requester_id == me, Friendship.addressee_id == User.id),
                and_(Friendship.addressee_id == me, Friendship.requester_id == User.id),
            ),
        )
        .where(Friendship.status == ACCEPTED)
        .order_by(User.dump_id, User.id)
    )
    return [(user, since) for user, since in rows.tuples()]


async def unfriend(session: AsyncSession, me: UUID, other: UUID) -> None:
    """Either friend may end it. Shared albums are not affected."""
    gone = await session.scalar(
        delete(Friendship)
        .where(_pair(me, other), Friendship.status == ACCEPTED)
        .returning(Friendship.id)
    )
    await session.commit()
    if gone is None:
        raise NotFound


async def are_friends(session: AsyncSession, a: UUID, b: UUID) -> bool:
    found = await session.scalar(
        select(Friendship.id).where(_pair(a, b), Friendship.status == ACCEPTED)
    )
    return found is not None


def _pair(a: UUID, b: UUID) -> ColumnElement[bool]:
    return or_(
        and_(Friendship.requester_id == a, Friendship.addressee_id == b),
        and_(Friendship.requester_id == b, Friendship.addressee_id == a),
    )


def _accept(row: Friendship) -> None:
    row.status = ACCEPTED
    row.accepted_at = datetime.now(UTC)


async def _delete_pending(
    session: AsyncSession, request_id: UUID, actor: ColumnElement[bool]
) -> None:
    gone = await session.scalar(
        delete(Friendship)
        .where(Friendship.id == request_id, Friendship.status == PENDING, actor)
        .returning(Friendship.id)
    )
    await session.commit()
    if gone is None:
        raise NotFound


async def _loaded(session: AsyncSession, friendship_id: UUID) -> Friendship:
    return await session.scalar(
        select(Friendship)
        .where(Friendship.id == friendship_id)
        .options(selectinload(Friendship.requester), selectinload(Friendship.addressee))
        .execution_options(populate_existing=True)
    )
