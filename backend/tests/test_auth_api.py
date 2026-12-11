"""Auth endpoints and the current-user dependency, end to end over HTTP."""

import hashlib
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
import pytest_asyncio
from conftest import TEST_BUNDLE_ID, TEST_NONCE, make_apple_token
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.database import get_session
from app.dependencies import get_current_user
from app.main import create_app
from app.models import User
from app.services.apple import AppleTokenVerifier
from app.services.tokens import create_access_token

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)

SECRET = "s" * 32


@pytest_asyncio.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],
    apple_key: rsa.RSAPrivateKey,
) -> AsyncIterator[httpx.AsyncClient]:
    settings = Settings(
        _env_file=None,
        database_url=os.environ["TEST_DATABASE_URL"],
        redis_url="redis://localhost:6379/0",
        jwt_secret=SECRET,
        apple_bundle_id=TEST_BUNDLE_ID,
        s3_bucket="dump-test",
        s3_access_key="test-access",
        s3_secret_key="test-secret",
    )
    verifier = AppleTokenVerifier(TEST_BUNDLE_ID, lambda _: apple_key.public_key())
    app = create_app(settings, verifier)

    async def test_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = test_session

    @app.get("/me")
    async def me(user: User = Depends(get_current_user)) -> dict[str, str]:  # noqa: B008
        return {"id": str(user.id)}

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http:
            yield http


async def new_nonce(client: httpx.AsyncClient) -> str:
    response = await client.post("/api/v1/auth/nonce")
    assert response.status_code == 200, response.text
    return response.json()["nonce"]


def apple_body(key: rsa.RSAPrivateKey, nonce: str, **claims: object) -> dict:
    """An identity token bound to the raw nonce, as the app sends it."""
    hashed = hashlib.sha256(nonce.encode()).hexdigest()
    return {
        "identity_token": make_apple_token(key, nonce=hashed, **claims),
        "nonce": nonce,
        "full_name": {"given_name": "Sam", "family_name": "Lee"},
    }


async def sign_in(client: httpx.AsyncClient, key: rsa.RSAPrivateKey) -> dict:
    nonce = await new_nonce(client)
    response = await client.post("/api/v1/auth/apple", json=apple_body(key, nonce))
    assert response.status_code == 200, response.text
    return response.json()


async def test_apple_sign_in_returns_tokens(
    client: httpx.AsyncClient, apple_key: rsa.RSAPrivateKey
) -> None:
    body = await sign_in(client, apple_key)
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    assert body["access_token"] and body["refresh_token"]
    assert body["user"]["display_name"] == "Sam Lee"
    assert body["user"]["email"] == "a@privaterelay.appleid.com"
    # TASK-60: the app shows the "choose a Dump ID" screen while this is null.
    assert body["user"]["dump_id"] is None


async def test_nonce_endpoint_issues_fresh_nonces(client: httpx.AsyncClient) -> None:
    """TASK-71: the server, not the app, makes the nonce."""
    first = await client.post("/api/v1/auth/nonce")
    second = await client.post("/api/v1/auth/nonce")
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    assert first.json()["expires_in"] == 600
    assert len(first.json()["nonce"]) >= 32
    assert first.json()["nonce"] != second.json()["nonce"]


async def test_sign_in_rejects_nonce_the_server_never_issued(
    client: httpx.AsyncClient, apple_key: rsa.RSAPrivateKey
) -> None:
    response = await client.post(
        "/api/v1/auth/apple", json=apple_body(apple_key, "made-up-by-the-app")
    )
    assert response.status_code == 401


async def test_nonce_works_only_once(
    client: httpx.AsyncClient, apple_key: rsa.RSAPrivateKey
) -> None:
    """TASK-71: a stolen identity token + nonce pair can't be replayed."""
    body = apple_body(apple_key, await new_nonce(client))
    assert (await client.post("/api/v1/auth/apple", json=body)).status_code == 200
    assert (await client.post("/api/v1/auth/apple", json=body)).status_code == 401


async def test_apple_sign_in_rejects_bad_token(
    client: httpx.AsyncClient, apple_key: rsa.RSAPrivateKey
) -> None:
    response = await client.post(
        "/api/v1/auth/apple",
        json={"identity_token": make_apple_token(apple_key), "nonce": "wrong"},
    )
    assert response.status_code == 401


async def test_apple_sign_in_reports_key_outage(
    client: httpx.AsyncClient, apple_key: rsa.RSAPrivateKey
) -> None:
    def network_down(_: str) -> object:
        raise jwt.PyJWKClientConnectionError("down")

    transport = client._transport
    assert isinstance(transport, httpx.ASGITransport)
    transport.app.state.apple_verifier = AppleTokenVerifier(  # type: ignore[attr-defined]
        TEST_BUNDLE_ID, network_down
    )
    response = await client.post(
        "/api/v1/auth/apple",
        json={"identity_token": make_apple_token(apple_key), "nonce": TEST_NONCE},
    )
    assert response.status_code == 503


async def test_refresh_and_logout_flow(
    client: httpx.AsyncClient, apple_key: rsa.RSAPrivateKey
) -> None:
    body = await sign_in(client, apple_key)
    refreshed = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert refreshed.status_code == 200
    new_token = refreshed.json()["refresh_token"]
    assert new_token != body["refresh_token"]
    logout = await client.post("/api/v1/auth/logout", json={"refresh_token": new_token})
    assert logout.status_code == 204
    again = await client.post("/api/v1/auth/refresh", json={"refresh_token": new_token})
    assert again.status_code == 401


async def test_protected_route_accepts_access_token(
    client: httpx.AsyncClient, apple_key: rsa.RSAPrivateKey
) -> None:
    body = await sign_in(client, apple_key)
    response = await client.get(
        "/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert response.status_code == 200
    assert UUID(response.json()["id"]) == UUID(body["user"]["id"])


@pytest.mark.parametrize(
    "case", ["none", "garbage", "refresh", "expired", "wrong_secret", "deleted"]
)
async def test_protected_route_rejects_bad_tokens(
    client: httpx.AsyncClient, apple_key: rsa.RSAPrivateKey, case: str
) -> None:
    body = await sign_in(client, apple_key)
    user_id = UUID(body["user"]["id"])
    now = datetime.now(UTC)
    token = {
        "none": None,
        "garbage": "not.a.jwt",
        "refresh": body["refresh_token"],
        "expired": create_access_token(user_id, SECRET, now - timedelta(minutes=16)),
        "wrong_secret": create_access_token(user_id, "o" * 32, now),
        "deleted": create_access_token(uuid4(), SECRET, now),
    }[case]
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = await client.get("/me", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
