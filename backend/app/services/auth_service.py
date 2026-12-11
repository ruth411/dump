"""Sign in with Apple, refresh-token rotation and logout."""

import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RefreshToken, SignInNonce, User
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
NONCE_TTL = timedelta(minutes=10)
STALE_AFTER = timedelta(days=7)


class InvalidRefreshToken(Exception):
    """Unknown, expired, revoked or reused refresh token."""


@dataclass(frozen=True)
class TokenPair:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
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
        if owner is not None and owner.apple_sub is None and identity.email_verified:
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


async def issue_nonce(session: AsyncSession, now: datetime | None = None) -> str:
    """A single-use nonce for the app to pass to Apple (TASK-71)."""
    raw = secrets.token_urlsafe(32)
    session.add(
        SignInNonce(
            nonce_hash=_nonce_hash(raw),
            expires_at=(now or datetime.now(UTC)) + NONCE_TTL,
        )
    )
    await session.commit()
    return raw


async def consume_nonce(
    session: AsyncSession, raw: str, now: datetime | None = None
) -> bool:
    """Use up a nonce this server issued; False if unknown, used or expired."""
    used = await session.scalar(
        delete(SignInNonce)
        .where(SignInNonce.nonce_hash == _nonce_hash(raw))
        .returning(SignInNonce.expires_at)
    )
    await session.commit()
    return used is not None and used > (now or datetime.now(UTC))


def _nonce_hash(raw: str) -> str:
    # The same SHA-256 hex digest Apple puts in the identity token's nonce claim.
    return hashlib.sha256(raw.encode()).hexdigest()


async def delete_stale_auth_rows(
    session: AsyncSession, now: datetime | None = None
) -> tuple[int, int]:
    """Delete refresh tokens a week past expiry, and expired nonces (TASK-70).

    Rotated tokens stay until they expire: presenting one is how a stolen
    token is caught. Expired tokens are refused anyway; the week only keeps
    them around for debugging. Returns (refresh tokens, nonces) deleted.
    """
    now = now or datetime.now(UTC)
    tokens = await session.execute(
        delete(RefreshToken).where(RefreshToken.expires_at < now - STALE_AFTER)
    )
    nonces = await session.execute(
        delete(SignInNonce).where(SignInNonce.expires_at <= now)
    )
    await session.commit()
    return tokens.rowcount, nonces.rowcount
