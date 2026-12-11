"""Friend requests and the friends list (TASK-61). Logic is in friend_service."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.dependencies import require_dump_id
from app.models import Friendship, User
from app.schemas.friends import (
    FriendOut,
    FriendRequestIn,
    FriendRequestOut,
    FriendRequestsOut,
)
from app.schemas.users import PublicUserOut
from app.services import friend_service

router = APIRouter(prefix="/api/v1/friends", tags=["friends"])
NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Friend request not found")


def _out(row: Friendship) -> FriendRequestOut:
    return FriendRequestOut(
        id=row.id,
        status=row.status,
        from_user=PublicUserOut.model_validate(row.requester),
        to_user=PublicUserOut.model_validate(row.addressee),
        created_at=row.created_at,
        accepted_at=row.accepted_at,
    )


@router.post("/requests", response_model=FriendRequestOut, status_code=201)
async def send_request(
    body: FriendRequestIn,
    response: Response,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    me: User = Depends(require_dump_id),  # noqa: B008
) -> FriendRequestOut:
    """201 for a new request; 200 when it already existed or accepted theirs."""
    try:
        sent = await friend_service.send_request(session, me.id, body.dump_id)
    except friend_service.NoSuchUser:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "No one has that Dump ID"
        ) from None
    except friend_service.CannotAddSelf:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "You can't add yourself"
        ) from None
    if not sent.created:
        response.status_code = status.HTTP_200_OK
    return _out(sent.friendship)


@router.get("/requests", response_model=FriendRequestsOut)
async def list_requests(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    me: User = Depends(require_dump_id),  # noqa: B008
) -> FriendRequestsOut:
    incoming, outgoing = await friend_service.list_requests(session, me.id)
    return FriendRequestsOut(
        incoming=[_out(r) for r in incoming], outgoing=[_out(r) for r in outgoing]
    )


@router.post("/requests/{request_id}/accept", response_model=FriendRequestOut)
async def accept(
    request_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    me: User = Depends(require_dump_id),  # noqa: B008
) -> FriendRequestOut:
    try:
        return _out(await friend_service.accept(session, me.id, request_id))
    except friend_service.NotFound:
        raise NOT_FOUND from None


@router.post("/requests/{request_id}/decline", status_code=204)
async def decline(
    request_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    me: User = Depends(require_dump_id),  # noqa: B008
) -> Response:
    try:
        await friend_service.decline(session, me.id, request_id)
    except friend_service.NotFound:
        raise NOT_FOUND from None
    return Response(status_code=204)


@router.delete("/requests/{request_id}", status_code=204)
async def cancel(
    request_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    me: User = Depends(require_dump_id),  # noqa: B008
) -> Response:
    try:
        await friend_service.cancel(session, me.id, request_id)
    except friend_service.NotFound:
        raise NOT_FOUND from None
    return Response(status_code=204)


@router.get("", response_model=list[FriendOut])
async def list_friends(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    me: User = Depends(require_dump_id),  # noqa: B008
) -> list[FriendOut]:
    friends = await friend_service.list_friends(session, me.id)
    return [
        FriendOut(user=PublicUserOut.model_validate(user), since=since)
        for user, since in friends
    ]


@router.delete("/{user_id}", status_code=204)
async def unfriend(
    user_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    me: User = Depends(require_dump_id),  # noqa: B008
) -> Response:
    try:
        await friend_service.unfriend(session, me.id, user_id)
    except friend_service.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not friends") from None
    return Response(status_code=204)
