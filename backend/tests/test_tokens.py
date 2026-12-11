"""Access JWTs and opaque refresh tokens."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest

from app.services.tokens import (
    ACCESS_TOKEN_TTL,
    InvalidAccessToken,
    create_access_token,
    decode_access_token,
    hash_refresh_token,
    new_refresh_token,
)

SECRET = "s" * 32


def test_access_token_round_trip() -> None:
    user_id = uuid4()
    token = create_access_token(user_id, SECRET, datetime.now(UTC))
    assert decode_access_token(token, SECRET) == user_id
    claims = jwt.decode(token, SECRET, algorithms=["HS256"])
    assert claims["type"] == "access"
    assert claims["iss"] == "dump-api"
    assert claims["exp"] - claims["iat"] == ACCESS_TOKEN_TTL.total_seconds() == 900


@pytest.mark.parametrize(
    "case",
    ["expired", "wrong_secret", "refresh_type", "bad_sub", "no_issuer", "other_issuer"],
)
def test_access_token_rejected(case: str) -> None:
    now = datetime.now(UTC)
    if case == "expired":
        token = create_access_token(uuid4(), SECRET, now - timedelta(minutes=16))
    elif case == "wrong_secret":
        token = create_access_token(uuid4(), "o" * 32, now)
    else:
        claims = {
            "sub": str(uuid4()),
            "iat": now,
            "exp": now + ACCESS_TOKEN_TTL,
            "iss": "dump-api",
        }
        claims["type"] = "refresh" if case == "refresh_type" else "access"
        if case == "bad_sub":
            claims["sub"] = "not-a-uuid"
        if case == "no_issuer":
            del claims["iss"]
        if case == "other_issuer":
            # TASK-69: another service's HS256 token signed with the same secret.
            claims["iss"] = "other-service"
        token = jwt.encode(claims, SECRET, algorithm="HS256")
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token, SECRET)


def test_refresh_tokens_are_random_and_hashed() -> None:
    raw, hashed = new_refresh_token()
    other_raw, _ = new_refresh_token()
    assert raw != other_raw
    assert hash_refresh_token(raw) == hashed != raw
    assert len(hashed) == 64
    assert int(hashed, 16) >= 0
