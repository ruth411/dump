"""TASK-61: friend requests by Dump ID, and the friends list."""

import asyncio
import os
from uuid import UUID, uuid4

import httpx
import pytest
from conftest import add_users
from conftest import auth_headers as headers
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services import friend_service

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)
Sessions = async_sessionmaker[AsyncSession]
REQUESTS = "/api/v1/friends/requests"


async def ask(api: httpx.AsyncClient, me: UUID, dump_id: str) -> httpx.Response:
    return await api.post(REQUESTS, json={"dump_id": dump_id}, headers=headers(me))


async def friends_of(api: httpx.AsyncClient, me: UUID) -> list[str]:
    response = await api.get("/api/v1/friends", headers=headers(me))
    assert response.status_code == 200
    return [item["user"]["dump_id"] for item in response.json()]


async def pending(api: httpx.AsyncClient, me: UUID) -> dict[str, list[str]]:
    body = (await api.get(REQUESTS, headers=headers(me))).json()
    return {
        "incoming": [r["from_user"]["dump_id"] for r in body["incoming"]],
        "outgoing": [r["to_user"]["dump_id"] for r in body["outgoing"]],
    }


async def test_request_then_accept_makes_friends(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, alex = await add_users(session_factory, "sam", "alex")
    sent = await ask(api, sam, "ALEX")
    assert sent.status_code == 201, sent.text
    request = sent.json()
    assert request["status"] == "pending"
    assert request["from_user"]["dump_id"] == "sam"
    assert request["to_user"]["dump_id"] == "alex"
    assert "email" not in request["to_user"]
    assert await pending(api, sam) == {"incoming": [], "outgoing": ["alex"]}
    assert await pending(api, alex) == {"incoming": ["sam"], "outgoing": []}
    assert await friends_of(api, sam) == []

    accepted = await api.post(
        f"{REQUESTS}/{request['id']}/accept", headers=headers(alex)
    )
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"
    assert accepted.json()["accepted_at"] is not None
    assert await friends_of(api, sam) == ["alex"]
    assert await friends_of(api, alex) == ["sam"]
    assert await pending(api, alex) == {"incoming": [], "outgoing": []}


async def test_asking_back_accepts_their_request(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, alex = await add_users(session_factory, "sam", "alex")
    await ask(api, sam, "alex")
    back = await ask(api, alex, "sam")
    assert back.status_code == 200
    assert back.json()["status"] == "accepted"
    assert await friends_of(api, sam) == ["alex"]


async def test_repeating_a_request_returns_the_same_one(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, _ = await add_users(session_factory, "sam", "alex")
    first = (await ask(api, sam, "alex")).json()
    again = await ask(api, sam, "alex")
    assert again.status_code == 200
    assert again.json()["id"] == first["id"]
    assert await pending(api, sam) == {"incoming": [], "outgoing": ["alex"]}


async def test_asking_an_existing_friend_returns_the_friendship(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, alex = await add_users(session_factory, "sam", "alex")
    await ask(api, sam, "alex")
    await ask(api, alex, "sam")
    again = await ask(api, sam, "alex")
    assert again.status_code == 200
    assert again.json()["status"] == "accepted"


async def test_simultaneous_requests_both_ways_make_one_friendship(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, alex = await add_users(session_factory, "sam", "alex")
    results = await asyncio.gather(ask(api, sam, "alex"), ask(api, alex, "sam"))
    assert all(r.status_code in (200, 201) for r in results), [r.text for r in results]
    assert await friends_of(api, sam) == ["alex"]
    assert await pending(api, sam) == {"incoming": [], "outgoing": []}


async def test_cannot_befriend_yourself_or_nobody(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    (sam,) = await add_users(session_factory, "sam")
    myself = await ask(api, sam, "sam")
    assert myself.status_code == 400
    assert myself.json()["detail"] == "You can't add yourself"
    nobody = await ask(api, sam, "nobody")
    assert nobody.status_code == 404
    assert nobody.json()["detail"] == "No one has that Dump ID"


async def test_decline_deletes_so_they_can_ask_again(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, alex = await add_users(session_factory, "sam", "alex")
    request = (await ask(api, sam, "alex")).json()
    declined = await api.post(
        f"{REQUESTS}/{request['id']}/decline", headers=headers(alex)
    )
    assert declined.status_code == 204
    assert await pending(api, sam) == {"incoming": [], "outgoing": []}
    assert (await ask(api, sam, "alex")).status_code == 201


async def test_requester_can_cancel(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, alex = await add_users(session_factory, "sam", "alex")
    request = (await ask(api, sam, "alex")).json()
    cancelled = await api.delete(f"{REQUESTS}/{request['id']}", headers=headers(sam))
    assert cancelled.status_code == 204
    assert await pending(api, alex) == {"incoming": [], "outgoing": []}


@pytest.mark.parametrize(
    ("actor", "action"),
    [
        ("sam", "accept"),  # can't accept your own request
        ("sam", "decline"),
        ("alex", "cancel"),  # can't cancel someone else's request
        ("kim", "accept"),  # strangers can't touch it
        ("kim", "decline"),
        ("kim", "cancel"),
    ],
)
async def test_only_the_right_person_can_answer_a_request(
    api: httpx.AsyncClient, session_factory: Sessions, actor: str, action: str
) -> None:
    sam, alex, kim = await add_users(session_factory, "sam", "alex", "kim")
    people = {"sam": sam, "alex": alex, "kim": kim}
    request = (await ask(api, sam, "alex")).json()
    url = f"{REQUESTS}/{request['id']}"
    if action == "cancel":
        response = await api.delete(url, headers=headers(people[actor]))
    else:
        response = await api.post(f"{url}/{action}", headers=headers(people[actor]))
    assert response.status_code == 404
    assert await pending(api, alex) == {"incoming": ["sam"], "outgoing": []}


async def test_accepted_friendship_is_not_a_request_any_more(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, alex = await add_users(session_factory, "sam", "alex")
    request = (await ask(api, sam, "alex")).json()
    url = f"{REQUESTS}/{request['id']}"
    await api.post(f"{url}/accept", headers=headers(alex))
    assert (await api.post(f"{url}/decline", headers=headers(alex))).status_code == 404
    assert (await api.delete(url, headers=headers(sam))).status_code == 404
    assert await friends_of(api, sam) == ["alex"]


async def test_either_friend_can_unfriend(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, alex = await add_users(session_factory, "sam", "alex")
    await ask(api, sam, "alex")
    await ask(api, alex, "sam")
    removed = await api.delete(f"/api/v1/friends/{sam}", headers=headers(alex))
    assert removed.status_code == 204
    assert await friends_of(api, sam) == []
    assert (await ask(api, sam, "alex")).status_code == 201
    again = await api.delete(f"/api/v1/friends/{sam}", headers=headers(alex))
    assert again.status_code == 404


async def test_unfriend_does_not_cancel_a_pending_request(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, alex = await add_users(session_factory, "sam", "alex")
    await ask(api, sam, "alex")
    response = await api.delete(f"/api/v1/friends/{sam}", headers=headers(alex))
    assert response.status_code == 404
    assert await pending(api, alex) == {"incoming": ["sam"], "outgoing": []}


async def test_friends_list_is_sorted_by_dump_id(
    api: httpx.AsyncClient, session_factory: Sessions
) -> None:
    sam, zoe, alex = await add_users(session_factory, "sam", "zoe", "alex")
    for other, dump_id in [(zoe, "zoe"), (alex, "alex")]:
        await ask(api, sam, dump_id)
        await ask(api, other, "sam")
    assert await friends_of(api, sam) == ["alex", "zoe"]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", REQUESTS),
        ("GET", REQUESTS),
        ("POST", REQUESTS + "/{id}/accept"),
        ("POST", REQUESTS + "/{id}/decline"),
        ("DELETE", REQUESTS + "/{id}"),
        ("GET", "/api/v1/friends"),
        ("DELETE", "/api/v1/friends/{id}"),
    ],
)
async def test_friend_routes_need_sign_in_and_a_dump_id(
    api: httpx.AsyncClient, session_factory: Sessions, method: str, path: str
) -> None:
    (newcomer,) = await add_users(session_factory, None)
    url = path.format(id=uuid4())
    body = {"json": {"dump_id": "sam"}} if method == "POST" else {}
    assert (await api.request(method, url, **body)).status_code == 401
    response = await api.request(method, url, headers=headers(newcomer), **body)
    assert response.status_code == 403
    assert response.json()["detail"] == "Choose a Dump ID first"


async def test_first_requests_both_ways_that_collide_make_one_friendship(
    api: httpx.AsyncClient,
    session_factory: Sessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TASK-78: both see no row, both insert; the loser retries and accepts."""
    sam, alex = await add_users(session_factory, "sam", "alex")
    original = friend_service._existing
    arrived = 0
    both_looked = asyncio.Event()

    async def existing_then_wait(*args: object) -> object:
        nonlocal arrived
        row = await original(*args)
        arrived += 1
        if arrived <= 2:  # only the first lookup of each request waits
            if arrived == 2:
                both_looked.set()
            await asyncio.wait_for(both_looked.wait(), timeout=5)
        return row

    monkeypatch.setattr(friend_service, "_existing", existing_then_wait)
    results = await asyncio.gather(ask(api, sam, "alex"), ask(api, alex, "sam"))
    assert sorted(r.status_code for r in results) == [200, 201], [
        r.text for r in results
    ]
    assert arrived == 3  # the retry looked again
    assert await friends_of(api, sam) == ["alex"]
    assert await pending(api, sam) == {"incoming": [], "outgoing": []}
