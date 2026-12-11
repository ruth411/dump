"""Authenticated trip flows and cross-user access against PostgreSQL."""

import asyncio
import os
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.database import get_session
from app.main import create_app
from app.models import Photo, User
from app.services import trip_service
from app.services.tokens import create_access_token

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)
SECRET = "s" * 32
TRIP = {"name": "Road trip", "date_start": "2026-06-01", "date_end": "2026-06-03"}


@pytest_asyncio.fixture
async def people(session_factory: async_sessionmaker[AsyncSession]) -> list[UUID]:
    users = [
        User(display_name=name, dump_id=name.lower())
        for name in ["Owner", "Friend", "Stranger"]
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


async def create_trip(client: httpx.AsyncClient, owner: UUID) -> dict:
    response = await client.post("/api/v1/trips", json=TRIP, headers=headers(owner))
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_and_member_visibility(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner, _, outsider = people
    trip = await create_trip(client, owner)
    assert re.fullmatch(r"[A-Z0-9]{8}", trip["invite_code"])
    assert trip["created_by"] == str(owner)
    assert (await client.get("/api/v1/trips", headers=headers(outsider))).json() == []
    listed = (await client.get("/api/v1/trips", headers=headers(owner))).json()
    assert [item["id"] for item in listed] == [trip["id"]]
    members = (
        await client.get(f"/api/v1/trips/{trip['id']}/members", headers=headers(owner))
    ).json()
    assert len(members) == 1 and members[0]["role"] == "owner"
    assert "email" not in members[0]
    assert members[0]["dump_id"] == "owner"
    for suffix in ["", "/members"]:
        assert (
            await client.get(
                f"/api/v1/trips/{trip['id']}{suffix}", headers=headers(outsider)
            )
        ).status_code == 404


async def test_join_is_case_insensitive_and_idempotent(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner, friend, _ = people
    trip = await create_trip(client, owner)
    url = f"/api/v1/trips/{trip['id']}/join"
    assert (
        await client.post(
            url, json={"invite_code": "WRONG123"}, headers=headers(friend)
        )
    ).status_code == 404
    for _ in range(2):
        response = await client.post(
            url,
            json={"invite_code": trip["invite_code"].lower()},
            headers=headers(friend),
        )
        assert response.status_code == 200
    members = (
        await client.get(f"/api/v1/trips/{trip['id']}/members", headers=headers(friend))
    ).json()
    assert len(members) == 2
    assert (
        await client.get(f"/api/v1/trips/{trip['id']}", headers=headers(friend))
    ).status_code == 200


async def test_only_owner_can_update(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner, friend, outsider = people
    trip = await create_trip(client, owner)
    url = f"/api/v1/trips/{trip['id']}"
    await client.post(
        url + "/join",
        json={"invite_code": trip["invite_code"]},
        headers=headers(friend),
    )
    body = TRIP | {"name": "Updated"}
    assert (
        await client.put(url, json=body, headers=headers(friend))
    ).status_code == 403
    assert (
        await client.put(url, json=body, headers=headers(outsider))
    ).status_code == 404
    response = await client.put(url, json=body, headers=headers(owner))
    assert response.status_code == 200 and response.json()["name"] == "Updated"
    assert (
        await client.put(
            url, json=TRIP | {"date_end": "2026-05-01"}, headers=headers(owner)
        )
    ).status_code == 422
    assert (
        await client.put(
            url, json=TRIP | {"cover_photo_id": str(uuid4())}, headers=headers(owner)
        )
    ).status_code == 422


async def test_simultaneous_joins_create_one_membership(
    client: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner, friend, _ = people
    trip = await create_trip(client, owner)
    responses = await asyncio.gather(
        *[
            client.post(
                f"/api/v1/trips/{trip['id']}/join",
                json={"invite_code": trip["invite_code"]},
                headers=headers(friend),
            )
            for _ in range(3)
        ]
    )
    assert all(response.status_code == 200 for response in responses)
    members = (
        await client.get(f"/api/v1/trips/{trip['id']}/members", headers=headers(owner))
    ).json()
    assert len(members) == 2


async def test_invite_collision_retries(
    client: httpx.AsyncClient, people: list[UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    codes = iter(["AAAA1111", "AAAA1111", "BBBB2222"])
    monkeypatch.setattr(trip_service, "generate_invite_code", lambda: next(codes))
    first = await create_trip(client, people[0])
    second = await create_trip(client, people[0])
    assert first["invite_code"] == "AAAA1111"
    assert second["invite_code"] == "BBBB2222"


async def test_cover_must_belong_to_trip(
    client: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    trip = await create_trip(client, people[0])
    other = await create_trip(client, people[0])
    async with session_factory() as session:
        photos = [
            Photo(
                trip_id=UUID(item["id"]),
                uploaded_by=people[0],
                s3_key="original.jpg",
                thumbnail_s3_key="thumb.jpg",
                phash="0" * 16,
                dhash="0" * 16,
                width=100,
                height=100,
                file_size_bytes=100,
            )
            for item in [trip, other]
        ]
        session.add_all(photos)
        await session.commit()
    url = f"/api/v1/trips/{trip['id']}"
    assert (
        await client.put(
            url,
            json=TRIP | {"cover_photo_id": str(photos[1].id)},
            headers=headers(people[0]),
        )
    ).status_code == 422
    result = await client.put(
        url,
        json=TRIP | {"cover_photo_id": str(photos[0].id)},
        headers=headers(people[0]),
    )
    assert result.status_code == 200
    assert result.json()["cover_photo_id"] == str(photos[0].id)


async def test_owner_rejoining_does_not_lose_owner_role(
    client: httpx.AsyncClient,
    people: list[UUID],
) -> None:
    trip = await create_trip(client, people[0])
    url = f"/api/v1/trips/{trip['id']}"
    assert (
        await client.post(
            url + "/join",
            json={"invite_code": trip["invite_code"]},
            headers=headers(people[0]),
        )
    ).status_code == 200
    members = (await client.get(url + "/members", headers=headers(people[0]))).json()
    assert len(members) == 1 and members[0]["role"] == "owner"


TRIP_ROUTES = [
    ("post", "/api/v1/trips"),
    ("get", "/api/v1/trips"),
    ("get", "/api/v1/trips/{id}"),
    ("put", "/api/v1/trips/{id}"),
    ("post", "/api/v1/trips/{id}/join"),
    ("get", "/api/v1/trips/{id}/members"),
]


@pytest.mark.parametrize("method,path", TRIP_ROUTES)
async def test_trip_routes_require_login(
    client: httpx.AsyncClient, method: str, path: str
) -> None:
    kwargs = {"json": TRIP} if method in ["post", "put"] else {}
    response = await client.request(method, path.format(id=uuid4()), **kwargs)
    assert response.status_code == 401


@pytest.mark.parametrize("method,path", TRIP_ROUTES)
async def test_trip_routes_require_a_dump_id(
    client: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    method: str,
    path: str,
) -> None:
    """TASK-60: albums need a Dump ID so members can be shown by it."""
    newcomer = User(display_name="New")
    async with session_factory() as session:
        session.add(newcomer)
        await session.commit()
    kwargs = {"json": TRIP} if method in ["post", "put"] else {}
    response = await client.request(
        method, path.format(id=uuid4()), headers=headers(newcomer.id), **kwargs
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Choose a Dump ID first"
