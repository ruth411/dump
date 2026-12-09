"""Sign-in, refresh rotation and logout against PostgreSQL."""

import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import RefreshToken, User
from app.services.apple import AppleIdentity
from app.services.auth_service import (
    DEFAULT_DISPLAY_NAME,
    InvalidRefreshToken,
    TokenPair,
    logout,
    refresh,
    sign_in_with_apple,
)
from app.services.tokens import hash_refresh_token

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)

SECRET = "s" * 32
SAM = AppleIdentity("apple-sam", "sam@privaterelay.appleid.com")
Sessions = async_sessionmaker[AsyncSession]


async def sign_in(
    sessions: Sessions,
    identity: AppleIdentity = SAM,
    name: str | None = "Sam Lee",
) -> TokenPair:
    async with sessions() as session:
        return await sign_in_with_apple(session, identity, name, SECRET)


async def test_first_sign_in_creates_user(session_factory: Sessions) -> None:
    pair = await sign_in(session_factory)
    assert (pair.user.apple_sub, pair.user.email, pair.user.display_name) == (
        "apple-sam",
        "sam@privaterelay.appleid.com",
        "Sam Lee",
    )
    assert pair.expires_in == 900
    async with session_factory() as session:
        stored = (await session.scalars(select(RefreshToken))).all()
    assert len(stored) == 1
    assert stored[0].token_hash == hash_refresh_token(pair.refresh_token)
    assert stored[0].token_hash != pair.refresh_token


async def test_returning_sign_in_keeps_profile(session_factory: Sessions) -> None:
    first = await sign_in(session_factory)
    again = await sign_in(session_factory, AppleIdentity("apple-sam", None), None)
    assert again.user.id == first.user.id
    assert again.user.display_name == "Sam Lee"
    assert again.user.email == "sam@privaterelay.appleid.com"


async def test_sign_in_without_name_uses_default(session_factory: Sessions) -> None:
    pair = await sign_in(session_factory, name=None)
    assert pair.user.display_name == DEFAULT_DISPLAY_NAME == "Dump user"


async def test_sign_in_joins_account_with_same_email(
    session_factory: Sessions,
) -> None:
    async with session_factory() as session:
        existing = User(email="SAM@example.com", display_name="Sam")
        session.add(existing)
        await session.commit()
    pair = await sign_in(session_factory, AppleIdentity("apple-sam", "sam@example.com"))
    assert pair.user.id == existing.id
    assert pair.user.apple_sub == "apple-sam"
    assert pair.user.display_name == "Sam"


async def test_sign_in_with_email_owned_by_other_apple_id(
    session_factory: Sessions,
) -> None:
    first = await sign_in(session_factory, AppleIdentity("apple-a", "x@example.com"))
    second = await sign_in(session_factory, AppleIdentity("apple-b", "x@example.com"))
    assert second.user.id != first.user.id
    assert second.user.email is None


async def test_returning_sign_in_skips_email_owned_by_other_user(
    session_factory: Sessions,
) -> None:
    await sign_in(session_factory, AppleIdentity("apple-a", "x@example.com"))
    b = await sign_in(session_factory, AppleIdentity("apple-b", "b@example.com"))
    again = await sign_in(session_factory, AppleIdentity("apple-b", "X@example.com"))
    assert again.user.id == b.user.id
    assert again.user.email == "b@example.com"


async def test_refresh_rotates(session_factory: Sessions) -> None:
    pair = await sign_in(session_factory)
    async with session_factory() as session:
        rotated = await refresh(session, pair.refresh_token, SECRET)
    assert rotated.refresh_token != pair.refresh_token
    assert rotated.user.id == pair.user.id
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, pair.refresh_token, SECRET)


async def test_reused_refresh_token_revokes_family(session_factory: Sessions) -> None:
    a = await sign_in(session_factory)
    async with session_factory() as session:
        b = await refresh(session, a.refresh_token, SECRET)
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, a.refresh_token, SECRET)
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, b.refresh_token, SECRET)


async def test_other_sign_ins_survive_family_revocation(
    session_factory: Sessions,
) -> None:
    phone = await sign_in(session_factory)
    tablet = await sign_in(session_factory)
    async with session_factory() as session:
        await refresh(session, phone.refresh_token, SECRET)
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, phone.refresh_token, SECRET)
    async with session_factory() as session:
        assert await refresh(session, tablet.refresh_token, SECRET)


async def test_expired_refresh_token_rejected(session_factory: Sessions) -> None:
    pair = await sign_in(session_factory)
    later = datetime.now(UTC) + timedelta(days=30, seconds=1)
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, pair.refresh_token, SECRET, now=later)


async def test_unknown_refresh_token_rejected(session_factory: Sessions) -> None:
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, "not-a-real-token", SECRET)


async def test_logout_revokes_and_is_idempotent(session_factory: Sessions) -> None:
    pair = await sign_in(session_factory)
    async with session_factory() as session:
        await logout(session, pair.refresh_token)
        await logout(session, pair.refresh_token)
        await logout(session, "unknown-token")
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, pair.refresh_token, SECRET)


async def test_concurrent_refresh_only_one_wins(session_factory: Sessions) -> None:
    pair = await sign_in(session_factory)
    token_hash = hash_refresh_token(pair.refresh_token)

    async def attempt() -> TokenPair | InvalidRefreshToken:
        async with session_factory() as session:
            try:
                return await refresh(session, pair.refresh_token, SECRET)
            except InvalidRefreshToken as error:
                return error

    # Hold the row so both refreshes start before either can finish, then let go.
    async with session_factory() as holder:
        await holder.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()
        )
        racers = asyncio.gather(attempt(), attempt())
        await asyncio.sleep(0.3)
        await holder.rollback()
    results = await racers
    assert sum(isinstance(r, TokenPair) for r in results) == 1


async def test_simultaneous_first_sign_ins_share_one_account(
    session_factory: Sessions,
) -> None:
    """A double tap on the very first sign-in must not fail on the unique Apple ID."""
    results = await asyncio.gather(*(sign_in(session_factory) for _ in range(3)))
    assert len({pair.user.id for pair in results}) == 1
