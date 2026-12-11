"""Authenticated trip flows and cross-user access against PostgreSQL."""

import asyncio
import os
import re
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from conftest import auth_headers as headers
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Photo, Trip, User
from app.services import trip_service

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)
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


async def create_trip(api: httpx.AsyncClient, owner: UUID) -> dict:
    response = await api.post("/api/v1/trips", json=TRIP, headers=headers(owner))
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_and_member_visibility(
    api: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner, _, outsider = people
    trip = await create_trip(api, owner)
    assert re.fullmatch(r"[A-Z0-9]{8}", trip["invite_code"])
    assert trip["created_by"] == str(owner)
    assert (await api.get("/api/v1/trips", headers=headers(outsider))).json() == []
    listed = (await api.get("/api/v1/trips", headers=headers(owner))).json()
    assert [item["id"] for item in listed] == [trip["id"]]
    members = (
        await api.get(f"/api/v1/trips/{trip['id']}/members", headers=headers(owner))
    ).json()
    assert len(members) == 1 and members[0]["role"] == "owner"
    assert "email" not in members[0]
    assert members[0]["dump_id"] == "owner"
    for suffix in ["", "/members"]:
        assert (
            await api.get(
                f"/api/v1/trips/{trip['id']}{suffix}", headers=headers(outsider)
            )
        ).status_code == 404


async def test_join_is_case_insensitive_and_idempotent(
    api: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner, friend, _ = people
    trip = await create_trip(api, owner)
    url = f"/api/v1/trips/{trip['id']}/join"
    assert (
        await api.post(url, json={"invite_code": "WRONG123"}, headers=headers(friend))
    ).status_code == 404
    for _ in range(2):
        response = await api.post(
            url,
            json={"invite_code": trip["invite_code"].lower()},
            headers=headers(friend),
        )
        assert response.status_code == 200
    members = (
        await api.get(f"/api/v1/trips/{trip['id']}/members", headers=headers(friend))
    ).json()
    assert len(members) == 2
    assert (
        await api.get(f"/api/v1/trips/{trip['id']}", headers=headers(friend))
    ).status_code == 200


async def test_only_owner_can_update(
    api: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner, friend, outsider = people
    trip = await create_trip(api, owner)
    url = f"/api/v1/trips/{trip['id']}"
    await api.post(
        url + "/join",
        json={"invite_code": trip["invite_code"]},
        headers=headers(friend),
    )
    body = TRIP | {"name": "Updated"}
    assert (await api.patch(url, json=body, headers=headers(friend))).status_code == 403
    assert (
        await api.patch(url, json=body, headers=headers(outsider))
    ).status_code == 404
    response = await api.patch(url, json=body, headers=headers(owner))
    assert response.status_code == 200 and response.json()["name"] == "Updated"
    assert (
        await api.patch(
            url, json=TRIP | {"date_end": "2026-05-01"}, headers=headers(owner)
        )
    ).status_code == 422
    assert (
        await api.patch(
            url, json=TRIP | {"cover_photo_id": str(uuid4())}, headers=headers(owner)
        )
    ).status_code == 422


async def test_edit_changes_only_the_fields_sent(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """TASK-58: renaming must not wipe the cover or the description."""
    owner = people[0]
    trip = await create_trip(api, owner)
    url = f"/api/v1/trips/{trip['id']}"
    async with session_factory() as session:
        photo = Photo(
            trip_id=UUID(trip["id"]),
            uploaded_by=owner,
            s3_key="original.jpg",
            thumbnail_s3_key="thumb.jpg",
            phash="0" * 16,
            dhash="0" * 16,
            width=100,
            height=100,
            file_size_bytes=100,
        )
        session.add(photo)
        await session.commit()
    first = await api.patch(
        url,
        json={"description": "Beach week", "cover_photo_id": str(photo.id)},
        headers=headers(owner),
    )
    assert first.status_code == 200, first.text
    renamed = await api.patch(url, json={"name": "Goa"}, headers=headers(owner))
    assert renamed.status_code == 200
    assert renamed.json() | {"name": "Goa"} == first.json() | {"name": "Goa"}
    assert renamed.json()["cover_photo_id"] == str(photo.id)
    assert renamed.json()["description"] == "Beach week"
    cleared = await api.patch(
        url, json={"description": None, "cover_photo_id": None}, headers=headers(owner)
    )
    assert cleared.json()["description"] is None
    assert cleared.json()["cover_photo_id"] is None
    assert cleared.json()["name"] == "Goa"


@pytest.mark.parametrize(
    "change",
    [
        {"name": None},
        {"name": "   "},
        {"date_start": None},
        {"date_end": None},
        {"date_end": "2026-05-31"},  # before the saved start (2026-06-01)
        {"date_start": "2026-06-04"},  # after the saved end (2026-06-03)
        {"invite_code": "AAAA1111"},
        {"created_by": str(uuid4())},
    ],
)
async def test_edit_rejects_bad_changes(
    api: httpx.AsyncClient, people: list[UUID], change: dict
) -> None:
    trip = await create_trip(api, people[0])
    url = f"/api/v1/trips/{trip['id']}"
    response = await api.patch(url, json=change, headers=headers(people[0]))
    assert response.status_code == 422
    after = (await api.get(url, headers=headers(people[0]))).json()
    assert after == trip


async def test_moving_both_dates_together_is_allowed(
    api: httpx.AsyncClient, people: list[UUID]
) -> None:
    trip = await create_trip(api, people[0])
    response = await api.patch(
        f"/api/v1/trips/{trip['id']}",
        json={"date_start": "2026-07-01", "date_end": "2026-07-05"},
        headers=headers(people[0]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["date_start"] == "2026-07-01"


async def test_trip_with_long_saved_description_still_loads(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """TASK-57: input limits must not run on responses."""
    trip = await create_trip(api, people[0])
    async with session_factory() as session:
        row = await session.get_one(Trip, UUID(trip["id"]))
        row.description = "x" * 12_000
        await session.commit()
    for url in ["/api/v1/trips", f"/api/v1/trips/{trip['id']}"]:
        response = await api.get(url, headers=headers(people[0]))
        assert response.status_code == 200, response.text


async def test_simultaneous_joins_create_one_membership(
    api: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner, friend, _ = people
    trip = await create_trip(api, owner)
    responses = await asyncio.gather(
        *[
            api.post(
                f"/api/v1/trips/{trip['id']}/join",
                json={"invite_code": trip["invite_code"]},
                headers=headers(friend),
            )
            for _ in range(3)
        ]
    )
    assert all(response.status_code == 200 for response in responses)
    members = (
        await api.get(f"/api/v1/trips/{trip['id']}/members", headers=headers(owner))
    ).json()
    assert len(members) == 2


async def test_invite_collision_retries(
    api: httpx.AsyncClient, people: list[UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    codes = iter(["AAAA1111", "AAAA1111", "BBBB2222"])
    monkeypatch.setattr(trip_service, "generate_invite_code", lambda: next(codes))
    first = await create_trip(api, people[0])
    second = await create_trip(api, people[0])
    assert first["invite_code"] == "AAAA1111"
    assert second["invite_code"] == "BBBB2222"


async def test_cover_must_belong_to_trip(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    trip = await create_trip(api, people[0])
    other = await create_trip(api, people[0])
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
        await api.patch(
            url,
            json=TRIP | {"cover_photo_id": str(photos[1].id)},
            headers=headers(people[0]),
        )
    ).status_code == 422
    result = await api.patch(
        url,
        json=TRIP | {"cover_photo_id": str(photos[0].id)},
        headers=headers(people[0]),
    )
    assert result.status_code == 200
    assert result.json()["cover_photo_id"] == str(photos[0].id)


async def test_owner_rejoining_does_not_lose_owner_role(
    api: httpx.AsyncClient,
    people: list[UUID],
) -> None:
    trip = await create_trip(api, people[0])
    url = f"/api/v1/trips/{trip['id']}"
    assert (
        await api.post(
            url + "/join",
            json={"invite_code": trip["invite_code"]},
            headers=headers(people[0]),
        )
    ).status_code == 200
    members = (await api.get(url + "/members", headers=headers(people[0]))).json()
    assert len(members) == 1 and members[0]["role"] == "owner"


TRIP_ROUTES = [
    ("post", "/api/v1/trips"),
    ("get", "/api/v1/trips"),
    ("get", "/api/v1/trips/{id}"),
    ("patch", "/api/v1/trips/{id}"),
    ("post", "/api/v1/trips/{id}/join"),
    ("get", "/api/v1/trips/{id}/members"),
]


@pytest.mark.parametrize("method,path", TRIP_ROUTES)
async def test_trip_routes_require_login(
    api: httpx.AsyncClient, method: str, path: str
) -> None:
    kwargs = {"json": TRIP} if method in ["post", "patch"] else {}
    response = await api.request(method, path.format(id=uuid4()), **kwargs)
    assert response.status_code == 401


@pytest.mark.parametrize("method,path", TRIP_ROUTES)
async def test_trip_routes_require_a_dump_id(
    api: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    method: str,
    path: str,
) -> None:
    """TASK-60: albums need a Dump ID so members can be shown by it."""
    newcomer = User(display_name="New")
    async with session_factory() as session:
        session.add(newcomer)
        await session.commit()
    kwargs = {"json": TRIP} if method in ["post", "patch"] else {}
    response = await api.request(
        method, path.format(id=uuid4()), headers=headers(newcomer.id), **kwargs
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Choose a Dump ID first"
