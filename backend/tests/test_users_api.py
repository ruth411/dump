"""TASK-60: Dump IDs — choose once, exact lookup, and the signed-in profile."""

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.database import get_session
from app.main import create_app
from app.models import User
from app.services.tokens import create_access_token

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)
SECRET = "s" * 32
PUBLIC_PROFILE_KEYS = {"id", "dump_id", "display_name", "avatar_url"}


@pytest_asyncio.fixture
async def people(session_factory: async_sessionmaker[AsyncSession]) -> list[UUID]:
    users = [
        User(display_name="Sam Lee", email="sam@example.com"),
        User(display_name="Alex Kim", email="alex@example.com"),
    ]
    async with session_factory() as session:
        session.add_all(users)
        await session.commit()
    return [user.id for user in users]


def headers(user_id: UUID) -> dict[str, str]:
    token = create_access_token(user_id, SECRET, datetime.now(UTC))
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[httpx.AsyncClient]:
    settings = Settings(
        _env_file=None,
        database_url=os.environ["TEST_DATABASE_URL"],
        redis_url="redis://localhost:6379/0",
        jwt_secret=SECRET,
        apple_bundle_id="com.example.dump",
    )
    app = create_app(settings)

    async def session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as value:
            yield value

    app.dependency_overrides[get_session] = session
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as value:
            yield value


async def choose(client: httpx.AsyncClient, user: UUID, dump_id: str) -> httpx.Response:
    return await client.put(
        "/api/v1/me/dump-id", json={"dump_id": dump_id}, headers=headers(user)
    )


async def test_me_has_no_dump_id_until_chosen(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    response = await client.get("/api/v1/me", headers=headers(people[0]))
    assert response.status_code == 200
    assert response.json() == {
        "id": str(people[0]),
        "email": "sam@example.com",
        "display_name": "Sam Lee",
        "avatar_url": None,
        "dump_id": None,
    }


async def test_choose_dump_id_stores_it_lowercase(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    response = await choose(client, people[0], "  Sam_Lee.1 ")
    assert response.status_code == 200, response.text
    assert response.json()["dump_id"] == "sam_lee.1"
    me = await client.get("/api/v1/me", headers=headers(people[0]))
    assert me.json()["dump_id"] == "sam_lee.1"


async def test_dump_id_can_only_be_chosen_once(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    assert (await choose(client, people[0], "sam_lee")).status_code == 200
    again = await choose(client, people[0], "sam_lee_2")
    assert again.status_code == 409
    assert again.json()["detail"] == "Dump ID already chosen"
    me = await client.get("/api/v1/me", headers=headers(people[0]))
    assert me.json()["dump_id"] == "sam_lee"


async def test_taken_dump_id_ignores_case(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    assert (await choose(client, people[0], "sam_lee")).status_code == 200
    taken = await choose(client, people[1], "SAM_LEE")
    assert taken.status_code == 409
    assert taken.json()["detail"] == "Dump ID is taken"
    me = await client.get("/api/v1/me", headers=headers(people[1]))
    assert me.json()["dump_id"] is None


async def test_simultaneous_claims_give_the_dump_id_to_one_person(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    results = await asyncio.gather(
        choose(client, people[0], "sam_lee"), choose(client, people[1], "sam_lee")
    )
    assert sorted(r.status_code for r in results) == [200, 409]


@pytest.mark.parametrize(
    "dump_id",
    [
        "ab",  # too short
        "a" * 21,  # too long
        "1sam",  # must start with a letter
        "_sam",
        ".sam",
        "sam lee",
        "sam-lee",
        "sam@lee",
        "såm",  # ASCII only
        "",
    ],
)
async def test_invalid_dump_ids_are_rejected(
    client: httpx.AsyncClient, people: list[UUID], dump_id: str
) -> None:
    response = await choose(client, people[0], dump_id)
    assert response.status_code == 422
    me = await client.get("/api/v1/me", headers=headers(people[0]))
    assert me.json()["dump_id"] is None


async def test_boundary_lengths_are_accepted(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    assert (await choose(client, people[0], "abc")).status_code == 200
    assert (await choose(client, people[1], "a" * 20)).status_code == 200


async def test_lookup_returns_public_profile_without_email(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    await choose(client, people[0], "sam_lee")
    response = await client.get(
        "/api/v1/users/by-dump-id/SAM_LEE", headers=headers(people[1])
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == PUBLIC_PROFILE_KEYS
    assert body == {
        "id": str(people[0]),
        "dump_id": "sam_lee",
        "display_name": "Sam Lee",
        "avatar_url": None,
    }


@pytest.mark.parametrize("query", ["sam", "sam_le", "sam_lee_", "sam%", "s_m_lee", "x"])
async def test_lookup_is_exact_match_only(
    client: httpx.AsyncClient, people: list[UUID], query: str
) -> None:
    await choose(client, people[0], "sam_lee")
    response = await client.get(
        f"/api/v1/users/by-dump-id/{query}", headers=headers(people[1])
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "No one has that Dump ID"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/me"),
        ("PUT", "/api/v1/me/dump-id"),
        ("GET", "/api/v1/users/by-dump-id/sam_lee"),
    ],
)
async def test_user_routes_require_sign_in(
    client: httpx.AsyncClient, method: str, path: str
) -> None:
    response = await client.request(method, path, json={"dump_id": "sam_lee"})
    assert response.status_code == 401
