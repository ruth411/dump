"""Authenticated trip flows and cross-user access against PostgreSQL."""

import asyncio
import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from conftest import auth_headers as headers
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import (
    DuplicateGroup,
    FaceCluster,
    FaceDetection,
    Friendship,
    Photo,
    Trip,
    TripMember,
    User,
)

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


async def befriend(
    sessions: async_sessionmaker[AsyncSession], a: UUID, b: UUID
) -> None:
    async with sessions() as session:
        session.add(
            Friendship(
                requester_id=a,
                addressee_id=b,
                status="accepted",
                accepted_at=datetime.now(UTC),
            )
        )
        await session.commit()


async def add_member(
    api: httpx.AsyncClient, actor: UUID, trip_id: str, user_id: UUID
) -> httpx.Response:
    return await api.post(
        f"/api/v1/trips/{trip_id}/members",
        json={"user_id": str(user_id)},
        headers=headers(actor),
    )


async def member_ids(api: httpx.AsyncClient, viewer: UUID, trip_id: str) -> list[str]:
    response = await api.get(
        f"/api/v1/trips/{trip_id}/members", headers=headers(viewer)
    )
    assert response.status_code == 200, response.text
    return [m["user_id"] for m in response.json()]


def photo_by(trip_id: str, uploader: UUID) -> Photo:
    return Photo(
        trip_id=UUID(trip_id),
        uploaded_by=uploader,
        s3_key="original.jpg",
        thumbnail_s3_key="thumb.jpg",
        phash="0" * 16,
        dhash="0" * 16,
        width=100,
        height=100,
        file_size_bytes=100,
    )


async def test_create_and_member_visibility(
    api: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner, _, outsider = people
    trip = await create_trip(api, owner)
    assert "invite_code" not in trip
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


async def test_owner_adds_a_friend_who_then_sees_the_album(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner, friend, _ = people
    await befriend(session_factory, friend, owner)
    trip = await create_trip(api, owner)
    added = await add_member(api, owner, trip["id"], friend)
    assert added.status_code == 201, added.text
    assert added.json()["user_id"] == str(friend)
    assert added.json()["dump_id"] == "friend"
    assert added.json()["role"] == "member"
    assert "email" not in added.json()
    again = await add_member(api, owner, trip["id"], friend)
    assert again.status_code == 200
    assert await member_ids(api, friend, trip["id"]) == [str(owner), str(friend)]
    listed = (await api.get("/api/v1/trips", headers=headers(friend))).json()
    assert [t["id"] for t in listed] == [trip["id"]]


async def test_only_friends_can_be_added(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner, friend, stranger = people
    trip = await create_trip(api, owner)
    async with session_factory() as session:
        session.add(
            Friendship(requester_id=owner, addressee_id=friend, status="pending")
        )
        await session.commit()
    for user_id in [stranger, friend, uuid4()]:  # pending isn't enough; nobody
        response = await add_member(api, owner, trip["id"], user_id)
        assert response.status_code == 422
        assert response.json()["detail"] == "Only your friends can be added"
    assert await member_ids(api, owner, trip["id"]) == [str(owner)]


async def test_only_the_owner_manages_members(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner, friend, stranger = people
    await befriend(session_factory, owner, friend)
    await befriend(session_factory, friend, stranger)
    trip = await create_trip(api, owner)
    await add_member(api, owner, trip["id"], friend)
    url = f"/api/v1/trips/{trip['id']}/members"
    assert (await add_member(api, friend, trip["id"], stranger)).status_code == 403
    assert (await add_member(api, stranger, trip["id"], friend)).status_code == 404
    removal = f"{url}/{friend}"
    assert (await api.delete(removal, headers=headers(friend))).status_code == 403
    assert (await api.delete(removal, headers=headers(stranger))).status_code == 404
    assert await member_ids(api, owner, trip["id"]) == [str(owner), str(friend)]


async def test_owner_removes_a_member_whose_photos_stay(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """User decision (TASK-56): a removed member's uploads stay in the album."""
    owner, friend, _ = people
    await befriend(session_factory, owner, friend)
    trip = await create_trip(api, owner)
    await add_member(api, owner, trip["id"], friend)
    async with session_factory() as session:
        photo = photo_by(trip["id"], friend)
        session.add(photo)
        await session.commit()
    url = f"/api/v1/trips/{trip['id']}"
    removed = await api.delete(f"{url}/members/{friend}", headers=headers(owner))
    assert removed.status_code == 204
    assert (await api.get(url, headers=headers(friend))).status_code == 404
    assert await member_ids(api, owner, trip["id"]) == [str(owner)]
    async with session_factory() as session:
        assert await session.get(Photo, photo.id) is not None
    again = await api.delete(f"{url}/members/{friend}", headers=headers(owner))
    assert again.status_code == 404


async def test_owner_cannot_be_removed(
    api: httpx.AsyncClient, people: list[UUID]
) -> None:
    owner = people[0]
    trip = await create_trip(api, owner)
    response = await api.delete(
        f"/api/v1/trips/{trip['id']}/members/{owner}", headers=headers(owner)
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "The owner can't be removed"
    assert await member_ids(api, owner, trip["id"]) == [str(owner)]


async def test_unfriending_does_not_remove_from_albums(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner, friend, _ = people
    await befriend(session_factory, owner, friend)
    trip = await create_trip(api, owner)
    await add_member(api, owner, trip["id"], friend)
    gone = await api.delete(f"/api/v1/friends/{owner}", headers=headers(friend))
    assert gone.status_code == 204
    assert await member_ids(api, friend, trip["id"]) == [str(owner), str(friend)]


async def test_only_owner_can_update(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner, friend, outsider = people
    trip = await create_trip(api, owner)
    url = f"/api/v1/trips/{trip['id']}"
    await befriend(session_factory, owner, friend)
    await add_member(api, owner, trip["id"], friend)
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


async def test_simultaneous_adds_create_one_membership(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner, friend, _ = people
    await befriend(session_factory, owner, friend)
    trip = await create_trip(api, owner)
    responses = await asyncio.gather(
        *[add_member(api, owner, trip["id"], friend) for _ in range(3)]
    )
    assert sorted(r.status_code for r in responses) == [200, 200, 201]
    assert await member_ids(api, owner, trip["id"]) == [str(owner), str(friend)]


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


async def test_adding_the_owner_keeps_owner_role(
    api: httpx.AsyncClient, people: list[UUID]
) -> None:
    trip = await create_trip(api, people[0])
    response = await add_member(api, people[0], trip["id"], people[0])
    assert response.status_code == 200
    assert response.json()["role"] == "owner"


async def test_member_leaves_and_their_photos_stay(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """TASK-56: leaving ends access only; uploads stay for everyone else."""
    owner, friend, _ = people
    await befriend(session_factory, owner, friend)
    trip = await create_trip(api, owner)
    await add_member(api, owner, trip["id"], friend)
    async with session_factory() as session:
        photo = photo_by(trip["id"], friend)
        session.add(photo)
        await session.commit()
    url = f"/api/v1/trips/{trip['id']}"
    left = await api.post(f"{url}/leave", headers=headers(friend))
    assert left.status_code == 204
    assert (await api.get(url, headers=headers(friend))).status_code == 404
    assert (await api.get("/api/v1/trips", headers=headers(friend))).json() == []
    assert await member_ids(api, owner, trip["id"]) == [str(owner)]
    async with session_factory() as session:
        assert await session.get(Photo, photo.id) is not None
    again = await api.post(f"{url}/leave", headers=headers(friend))
    assert again.status_code == 404


async def test_owner_cannot_leave(api: httpx.AsyncClient, people: list[UUID]) -> None:
    """User decision (TASK-56): the owner can only delete the album."""
    trip = await create_trip(api, people[0])
    url = f"/api/v1/trips/{trip['id']}"
    response = await api.post(f"{url}/leave", headers=headers(people[0]))
    assert response.status_code == 422
    assert (
        response.json()["detail"] == "The owner can't leave; delete the album instead"
    )
    assert (await api.get(url, headers=headers(people[0]))).status_code == 200


async def test_only_the_owner_can_delete(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner, friend, stranger = people
    await befriend(session_factory, owner, friend)
    trip = await create_trip(api, owner)
    await add_member(api, owner, trip["id"], friend)
    url = f"/api/v1/trips/{trip['id']}"
    assert (await api.delete(url, headers=headers(friend))).status_code == 403
    assert (await api.delete(url, headers=headers(stranger))).status_code == 404
    assert (await api.get(url, headers=headers(friend))).status_code == 200


async def test_owner_deletes_the_whole_album(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """TASK-56: everything in the album goes, whoever uploaded it."""
    owner, friend, _ = people
    await befriend(session_factory, owner, friend)
    trip = await create_trip(api, owner)
    kept = await create_trip(api, owner)
    await add_member(api, owner, trip["id"], friend)
    async with session_factory() as session:
        photos = [photo_by(trip["id"], owner), photo_by(trip["id"], friend)]
        other_photo = photo_by(kept["id"], owner)
        session.add_all([*photos, other_photo])
        await session.flush()
        group = DuplicateGroup(trip_id=UUID(trip["id"]), best_photo_id=photos[0].id)
        session.add(group)
        await session.flush()
        photos[1].duplicate_group_id = group.id
        face = FaceDetection(
            photo_id=photos[1].id,
            bounding_box={"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2},
            embedding=[0.0] * 512,
            confidence=0.9,
        )
        session.add(face)
        await session.flush()
        cluster = FaceCluster(
            trip_id=UUID(trip["id"]), representative_face_id=face.id, claimed_by=friend
        )
        session.add(cluster)
        await session.flush()
        face.cluster_id = cluster.id
        row = await session.get_one(Trip, UUID(trip["id"]))
        row.cover_photo_id = photos[0].id
        await session.commit()
    url = f"/api/v1/trips/{trip['id']}"
    deleted = await api.delete(url, headers=headers(owner))
    assert deleted.status_code == 204, deleted.text
    for person in [owner, friend]:
        assert (await api.get(url, headers=headers(person))).status_code == 404
    listed = (await api.get("/api/v1/trips", headers=headers(owner))).json()
    assert [t["id"] for t in listed] == [kept["id"]]
    async with session_factory() as session:
        trip_id = UUID(trip["id"])
        for model, column in [
            (Trip, Trip.id),
            (TripMember, TripMember.trip_id),
            (Photo, Photo.trip_id),
            (FaceCluster, FaceCluster.trip_id),
            (DuplicateGroup, DuplicateGroup.trip_id),
        ]:
            count = await session.scalar(
                select(func.count()).select_from(model).where(column == trip_id)
            )
            assert count == 0, model.__name__
        assert await session.get(FaceDetection, face.id) is None
        assert await session.get(Photo, other_photo.id) is not None
    assert (await api.delete(url, headers=headers(owner))).status_code == 404


TRIP_ROUTES = [
    ("post", "/api/v1/trips"),
    ("get", "/api/v1/trips"),
    ("get", "/api/v1/trips/{id}"),
    ("patch", "/api/v1/trips/{id}"),
    ("post", "/api/v1/trips/{id}/members"),
    ("delete", "/api/v1/trips/{id}/members/{id}"),
    ("post", "/api/v1/trips/{id}/leave"),
    ("delete", "/api/v1/trips/{id}"),
    ("get", "/api/v1/trips/{id}/members"),
]


@pytest.mark.parametrize("method,path", TRIP_ROUTES)
async def test_trip_routes_require_login(
    api: httpx.AsyncClient, method: str, path: str
) -> None:
    kwargs = (
        {"json": TRIP | {"user_id": str(uuid4())}}
        if method in ["post", "patch"]
        else {}
    )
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
    kwargs = (
        {"json": TRIP | {"user_id": str(uuid4())}}
        if method in ["post", "patch"]
        else {}
    )
    response = await api.request(
        method, path.format(id=uuid4()), headers=headers(newcomer.id), **kwargs
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Choose a Dump ID first"


async def hold_trip_while(
    session_factory: async_sessionmaker[AsyncSession], trip_id: str, *calls
) -> list[httpx.Response]:
    """Start the calls while the album row is locked, then let them race."""
    async with session_factory() as holder:
        await holder.execute(
            select(Trip).where(Trip.id == UUID(trip_id)).with_for_update()
        )
        tasks = []
        for call in calls:
            tasks.append(asyncio.ensure_future(call))
            await asyncio.sleep(0.15)
        await holder.rollback()
    return list(await asyncio.gather(*tasks))


async def test_simultaneous_date_edits_never_break_the_date_order(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """TASK-74: each edit alone is fine; together they'd end before they start."""
    owner = people[0]
    trip = await create_trip(api, owner)
    url = f"/api/v1/trips/{trip['id']}"
    responses = await hold_trip_while(
        session_factory,
        trip["id"],
        api.patch(url, json={"date_start": "2026-06-03"}, headers=headers(owner)),
        api.patch(url, json={"date_end": "2026-06-01"}, headers=headers(owner)),
    )
    assert sorted(r.status_code for r in responses) == [200, 422]
    saved = (await api.get(url, headers=headers(owner))).json()
    assert saved["date_start"] <= saved["date_end"]


async def test_adding_a_member_while_the_album_is_deleted(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """TASK-74: the add finds the album gone (404), not a database error."""
    owner, friend, _ = people
    await befriend(session_factory, owner, friend)
    trip = await create_trip(api, owner)
    url = f"/api/v1/trips/{trip['id']}"
    deleted, added = await hold_trip_while(
        session_factory,
        trip["id"],
        api.delete(url, headers=headers(owner)),
        add_member(api, owner, trip["id"], friend),
    )
    assert (deleted.status_code, added.status_code) == (204, 404)


async def test_editing_while_the_album_is_deleted(
    api: httpx.AsyncClient,
    people: list[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner = people[0]
    trip = await create_trip(api, owner)
    url = f"/api/v1/trips/{trip['id']}"
    deleted, edited = await hold_trip_while(
        session_factory,
        trip["id"],
        api.delete(url, headers=headers(owner)),
        api.patch(url, json={"name": "Renamed"}, headers=headers(owner)),
    )
    assert (deleted.status_code, edited.status_code) == (204, 404)
