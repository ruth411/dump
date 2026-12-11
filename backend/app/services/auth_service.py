"""Sign in with Apple, refresh-token rotation and logout."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RefreshToken, User
from app.services.apple import AppleIdentity
from app.services.tokens import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    create_access_token,
    hash_refresh_token,
    new_refresh_token,
)

DEFAULT_DISPLAY_NAME = "Dump user"
# TASK-72: a token rotated this recently and presented again is a retry after a
# lost reply, not theft: refuse it but keep the sign-in.
REUSE_GRACE = timedelta(seconds=60)


class InvalidRefreshToken(Exception):
    """Unknown, expired, revoked or reused refresh token."""


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    user: User


async def sign_in_with_apple(
    session: AsyncSession,
    identity: AppleIdentity,
    display_name: str | None,
    secret: str,
    now: datetime | None = None,
) -> TokenPair:
    """Find or create the person's account and start a new token family."""
    now = now or datetime.now(UTC)
    try:
        return await _sign_in_once(session, identity, display_name, secret, now)
    except IntegrityError:
        # A simultaneous request (e.g. a double tap) created the account or took
        # the email first. Its row is committed now, so a second pass finds it.
        await session.rollback()
        return await _sign_in_once(session, identity, display_name, secret, now)


async def _sign_in_once(
    session: AsyncSession,
    identity: AppleIdentity,
    display_name: str | None,
    secret: str,
    now: datetime,
) -> TokenPair:
    user = await session.scalar(select(User).where(User.apple_sub == identity.sub))
    if user is not None:
        # Apple sends email only sometimes; keep the old one unless it changed
        # and no one else already uses the new one. Never touch the name.
        if identity.email and not await _email_owner(session, identity.email):
            user.email = identity.email
    else:
        owner = await _email_owner(session, identity.email) if identity.email else None
        if owner is not None and owner.apple_sub is None:
            # User decision: an account with the same email is joined.
            owner.apple_sub = identity.sub
            user = owner
        else:
            user = User(
                apple_sub=identity.sub,
                email=None if owner is not None else identity.email,
                display_name=display_name or DEFAULT_DISPLAY_NAME,
            )
            session.add(user)
            await session.flush()
    pair = await _issue_pair(session, user, uuid4(), secret, now)
    await session.commit()
    return pair


async def refresh(
    session: AsyncSession,
    raw_token: str,
    secret: str,
    now: datetime | None = None,
) -> TokenPair:
    """Swap a refresh token for a new pair; a reused token ends its family."""
    now = now or datetime.now(UTC)
    # Row lock: of two simultaneous refreshes, the second sees the first's revoke.
    token = await session.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == hash_refresh_token(raw_token))
        .with_for_update()
    )
    if token is None or token.expires_at <= now:
        await session.rollback()
        raise InvalidRefreshToken
    if token.revoked_at is not None:
        if token.rotated_at is not None and now - token.rotated_at <= REUSE_GRACE:
            # A retry after a lost reply: the newer token stays valid.
            await session.rollback()
            raise InvalidRefreshToken
        # Presented again after the grace, logout or revocation: assume theft.
        await session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == token.family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await session.commit()
        raise InvalidRefreshToken
    token.revoked_at = now
    token.rotated_at = now
    user = await session.get_one(User, token.user_id)
    pair = await _issue_pair(session, user, token.family_id, secret, now)
    await session.commit()
    return pair


async def logout(
    session: AsyncSession, raw_token: str, now: datetime | None = None
) -> None:
    """Revoke the token if it is live; unknown tokens are silently ignored."""
    await session.execute(
        update(RefreshToken)
        .where(
            RefreshToken.token_hash == hash_refresh_token(raw_token),
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=now or datetime.now(UTC))
    )
    await session.commit()


async def _email_owner(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(
        select(User).where(func.lower(User.email) == email.lower())
    )


async def _issue_pair(
    session: AsyncSession,
    user: User,
    family_id: UUID,
    secret: str,
    now: datetime,
) -> TokenPair:
    raw, token_hash = new_refresh_token()
    session.add(
        RefreshToken(
            user_id=user.id,
            family_id=family_id,
            token_hash=token_hash,
            expires_at=now + REFRESH_TOKEN_TTL,
        )
    )
    await session.flush()
    return TokenPair(
        access_token=create_access_token(user.id, secret, now),
        refresh_token=raw,
        expires_in=int(ACCESS_TOKEN_TTL.total_seconds()),
        user=user,
    )
