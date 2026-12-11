"""Sign-in, refresh rotation and logout against PostgreSQL."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import RefreshToken, User
from app.services.apple import AppleIdentity
from app.services.auth_service import (
    DEFAULT_DISPLAY_NAME,
    NONCE_TTL,
    REUSE_GRACE,
    STALE_AFTER,
    InvalidRefreshToken,
    TokenPair,
    consume_nonce,
    delete_stale_auth_rows,
    issue_nonce,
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
SAM = AppleIdentity("apple-sam", "sam@privaterelay.appleid.com", email_verified=True)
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
    pair = await sign_in(
        session_factory,
        AppleIdentity("apple-sam", "sam@example.com", email_verified=True),
    )
    assert pair.user.id == existing.id
    assert pair.user.apple_sub == "apple-sam"
    assert pair.user.display_name == "Sam"


async def test_sign_in_does_not_join_on_unverified_email(
    session_factory: Sessions,
) -> None:
    """TASK-69: only an email Apple has verified may claim an existing account."""
    async with session_factory() as session:
        existing = User(email="sam@example.com", display_name="Sam")
        session.add(existing)
        await session.commit()
    unverified = AppleIdentity("apple-x", "sam@example.com", email_verified=False)
    pair = await sign_in(session_factory, unverified)
    assert pair.user.id != existing.id
    assert pair.user.email is None
    async with session_factory() as session:
        assert (await session.get_one(User, existing.id)).apple_sub is None


async def test_sign_in_with_email_owned_by_other_apple_id(
    session_factory: Sessions,
) -> None:
    first = await sign_in(
        session_factory, AppleIdentity("apple-a", "x@example.com", email_verified=True)
    )
    second = await sign_in(
        session_factory, AppleIdentity("apple-b", "x@example.com", email_verified=True)
    )
    assert second.user.id != first.user.id
    assert second.user.email is None


async def test_returning_sign_in_skips_email_owned_by_other_user(
    session_factory: Sessions,
) -> None:
    await sign_in(
        session_factory, AppleIdentity("apple-a", "x@example.com", email_verified=True)
    )
    b = await sign_in(
        session_factory, AppleIdentity("apple-b", "b@example.com", email_verified=True)
    )
    again = await sign_in(
        session_factory, AppleIdentity("apple-b", "X@example.com", email_verified=True)
    )
    assert again.user.id == b.user.id
    assert again.user.email == "b@example.com"


async def test_returning_sign_in_ignores_unverified_new_email(
    session_factory: Sessions,
) -> None:
    """Review fix: only a verified email replaces the saved one."""
    first = await sign_in(
        session_factory, AppleIdentity("apple-b", "b@example.com", email_verified=True)
    )
    again = await sign_in(
        session_factory,
        AppleIdentity("apple-b", "new@example.com", email_verified=False),
    )
    assert again.user.id == first.user.id
    assert again.user.email == "b@example.com"


async def test_refresh_rotates(session_factory: Sessions) -> None:
    pair = await sign_in(session_factory)
    async with session_factory() as session:
        rotated = await refresh(session, pair.refresh_token, SECRET)
    assert rotated.refresh_token != pair.refresh_token
    assert rotated.user.id == pair.user.id
    after_grace = datetime.now(UTC) + REUSE_GRACE + timedelta(seconds=1)
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, pair.refresh_token, SECRET, now=after_grace)


async def test_reused_refresh_token_revokes_family(session_factory: Sessions) -> None:
    a = await sign_in(session_factory)
    async with session_factory() as session:
        b = await refresh(session, a.refresh_token, SECRET)
    after_grace = datetime.now(UTC) + REUSE_GRACE + timedelta(seconds=1)
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, a.refresh_token, SECRET, now=after_grace)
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
    after_grace = datetime.now(UTC) + REUSE_GRACE + timedelta(seconds=1)
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, phone.refresh_token, SECRET, now=after_grace)
    async with session_factory() as session:
        assert await refresh(session, tablet.refresh_token, SECRET)


async def test_retry_within_grace_keeps_the_sign_in(session_factory: Sessions) -> None:
    """TASK-72: a lost reply makes the app retry the old token; don't sign out."""
    a = await sign_in(session_factory)
    async with session_factory() as session:
        b = await refresh(session, a.refresh_token, SECRET)
    retry_at = datetime.now(UTC) + REUSE_GRACE - timedelta(seconds=5)
    async with session_factory() as session:
        # Review fix: the reply with b was lost, so the retry must hand b over.
        retried = await refresh(session, a.refresh_token, SECRET, now=retry_at)
    assert retried.refresh_token == b.refresh_token
    assert retried.user.id == a.user.id
    async with session_factory() as session:
        assert await refresh(session, retried.refresh_token, SECRET, now=retry_at)


async def test_retry_after_successor_was_used_is_refused(
    session_factory: Sessions,
) -> None:
    """If b was already swapped too, a's retry gets nothing (but no sign-out)."""
    a = await sign_in(session_factory)
    async with session_factory() as session:
        b = await refresh(session, a.refresh_token, SECRET)
    async with session_factory() as session:
        c = await refresh(session, b.refresh_token, SECRET)
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, a.refresh_token, SECRET)
    async with session_factory() as session:
        assert await refresh(session, c.refresh_token, SECRET)


async def test_grace_is_sixty_seconds() -> None:
    assert timedelta(seconds=60) == REUSE_GRACE


async def test_logged_out_token_gets_no_grace(session_factory: Sessions) -> None:
    """TASK-72: only rotation earns the grace; logout is not a lost reply."""
    a = await sign_in(session_factory)
    async with session_factory() as session:
        b = await refresh(session, a.refresh_token, SECRET)
        await logout(session, b.refresh_token)
    async with session_factory() as session:
        row = await session.scalar(
            select(RefreshToken).where(
                RefreshToken.token_hash == hash_refresh_token(b.refresh_token)
            )
        )
    assert row is not None and row.revoked_at is not None and row.rotated_at is None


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


async def test_logout_ends_the_whole_sign_in(session_factory: Sessions) -> None:
    """Review fix: signing out with an older token also ends its successors."""
    a = await sign_in(session_factory)
    async with session_factory() as session:
        b = await refresh(session, a.refresh_token, SECRET)
        await logout(session, a.refresh_token)
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, b.refresh_token, SECRET)


async def test_logout_racing_a_refresh_leaves_nothing_live(
    session_factory: Sessions,
) -> None:
    """Review fix: a token issued by a refresh that won the lock is ended too."""
    pair = await sign_in(session_factory)
    token_hash = hash_refresh_token(pair.refresh_token)

    async def refresh_it() -> TokenPair:
        async with session_factory() as session:
            return await refresh(session, pair.refresh_token, SECRET)

    async def log_out() -> None:
        async with session_factory() as session:
            await logout(session, pair.refresh_token)

    async with session_factory() as holder:
        await holder.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()
        )
        refreshed = asyncio.ensure_future(refresh_it())
        await asyncio.sleep(0.2)
        logged_out = asyncio.ensure_future(log_out())
        await asyncio.sleep(0.2)
        await holder.rollback()
    new_pair = await refreshed
    await logged_out
    async with session_factory() as session:
        with pytest.raises(InvalidRefreshToken):
            await refresh(session, new_pair.refresh_token, SECRET)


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
    # TASK-72: the second is a retry within the grace and gets the same new token.
    assert all(isinstance(r, TokenPair) for r in results), results
    assert results[0].refresh_token == results[1].refresh_token
    async with session_factory() as session:
        assert await refresh(session, results[0].refresh_token, SECRET)


async def test_simultaneous_first_sign_ins_share_one_account(
    session_factory: Sessions,
) -> None:
    """A double tap on the very first sign-in must not fail on the unique Apple ID."""
    results = await asyncio.gather(*(sign_in(session_factory) for _ in range(3)))
    assert len({pair.user.id for pair in results}) == 1


async def test_nonce_expires_after_ten_minutes(session_factory: Sessions) -> None:
    """TASK-71: Apple tokens live about 10 minutes, so nonces do too."""
    assert timedelta(minutes=10) == NONCE_TTL
    now = datetime.now(UTC)
    async with session_factory() as session:
        fresh = await issue_nonce(session, now)
        stale = await issue_nonce(session, now)
    async with session_factory() as session:
        assert await consume_nonce(
            session, fresh, now + NONCE_TTL - timedelta(seconds=1)
        )
        assert not await consume_nonce(session, stale, now + NONCE_TTL)
        assert not await consume_nonce(session, fresh, now)


def test_token_pair_repr_hides_tokens() -> None:
    """TASK-69: a debug log of a TokenPair must not leak usable tokens."""
    pair = TokenPair("access-secret", "refresh-secret", 900, User(display_name="S"))
    assert "access-secret" not in repr(pair)
    assert "refresh-secret" not in repr(pair)


async def test_cleanup_deletes_only_stale_rows(session_factory: Sessions) -> None:
    """TASK-70: expired rows go; rows that still catch reuse stay."""
    now = datetime.now(UTC)
    rows = {
        "long_expired": RefreshToken(expires_at=now - STALE_AFTER - timedelta(hours=1)),
        "just_expired": RefreshToken(expires_at=now - timedelta(hours=1)),
        "revoked_live": RefreshToken(
            expires_at=now + timedelta(days=20), revoked_at=now - timedelta(days=9)
        ),
        "live": RefreshToken(expires_at=now + timedelta(days=20)),
    }
    user = User(display_name="Sam")
    async with session_factory() as session:
        session.add(user)
        await session.flush()
        for name, row in rows.items():
            row.user_id, row.family_id = user.id, uuid4()
            row.token_hash = hash_refresh_token(name)
        session.add_all(rows.values())
        await session.commit()
        live_nonce = await issue_nonce(session, now)
        old_nonce = await issue_nonce(session, now - NONCE_TTL - timedelta(seconds=1))
    async with session_factory() as session:
        counts = await delete_stale_auth_rows(session, now)
    assert counts == (1, 1)
    async with session_factory() as session:
        left = set(await session.scalars(select(RefreshToken.token_hash)))
        assert left == {
            hash_refresh_token(n) for n in ["just_expired", "revoked_live", "live"]
        }
        assert await consume_nonce(session, live_nonce, now)
        assert not await consume_nonce(session, old_nonce, now)


def test_stale_rows_kept_a_week_after_expiry() -> None:
    assert timedelta(days=7) == STALE_AFTER
