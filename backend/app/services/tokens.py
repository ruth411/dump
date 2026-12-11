"""Short-lived access JWTs and long-lived opaque refresh tokens."""

import hashlib
import secrets
from datetime import datetime, timedelta
from uuid import UUID

import jwt

ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=30)
_ALGORITHM = "HS256"
# Only tokens this API issued; other HS256 tokens sharing the secret don't pass.
ISSUER = "dump-api"


class InvalidAccessToken(Exception):
    """Missing, expired, forged or not an access token."""


def create_access_token(user_id: UUID, secret: str, now: datetime) -> str:
    claims = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + ACCESS_TOKEN_TTL,
        "type": "access",
        "iss": ISSUER,
    }
    return jwt.encode(claims, secret, algorithm=_ALGORITHM)


def decode_access_token(token: str, secret: str) -> UUID:
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[_ALGORITHM],
            issuer=ISSUER,
            options={"require": ["exp", "iat", "sub", "type", "iss"]},
        )
        if claims["type"] != "access":
            raise InvalidAccessToken("not an access token")
        return UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError) as error:
        raise InvalidAccessToken from error


def hash_refresh_token(raw: str) -> str:
    """Only this hash is stored, so a database leak exposes no usable tokens."""
    return hashlib.sha256(raw.encode()).hexdigest()


def new_refresh_token() -> tuple[str, str]:
    """Return (raw token for the client, hash for the database)."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_refresh_token(raw)
