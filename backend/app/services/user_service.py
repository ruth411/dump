"""Dump IDs: choose once, then others find you by exact match (TASK-60)."""

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User


class DumpIdTaken(Exception):
    """Someone else already has this Dump ID."""


class DumpIdAlreadyChosen(Exception):
    """This person already has a Dump ID; changing it is a later feature."""


async def choose_dump_id(session: AsyncSession, user_id: UUID, dump_id: str) -> User:
    """Set the caller's Dump ID once; dump_id must already be normalized.

    The conditional UPDATE makes "set once" hold under concurrent requests, and
    the unique constraint decides who gets a Dump ID two people claim at once.
    """
    try:
        user = await session.scalar(
            update(User)
            .where(User.id == user_id, User.dump_id.is_(None))
            .values(dump_id=dump_id)
            .returning(User)
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise DumpIdTaken from None
    if user is None:
        raise DumpIdAlreadyChosen
    return user


async def find_by_dump_id(session: AsyncSession, dump_id: str) -> User | None:
    """Exact match only (ignoring case); no partial search or browsing."""
    return await session.scalar(select(User).where(User.dump_id == dump_id.lower()))
