"""Authenticated trip management routes."""

from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.dependencies import get_photo_jobs, require_dump_id
from app.models import Trip, User
from app.schemas.trips import MemberAdd, MemberOut, TripCreate, TripOut, TripUpdate
from app.services import photo_outbox, trip_service
from app.services.photo_jobs import PhotoJobs

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


@router.post("", status_code=201, response_model=TripOut)
async def create_trip(
    body: TripCreate,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
) -> Trip:
    return await trip_service.create_trip(session, user.id, body)


@router.get("", response_model=list[TripOut])
async def list_trips(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
) -> list[Trip]:
    return await trip_service.list_trips(session, user.id)


@router.get("/{trip_id}", response_model=TripOut)
async def get_trip(
    trip_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
) -> Trip:
    return await trip_service.get_trip(session, trip_id, user.id)


@router.patch("/{trip_id}", response_model=TripOut)
async def update_trip(
    trip_id: UUID,
    body: TripUpdate,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
) -> Trip:
    return await trip_service.update_trip(session, trip_id, user.id, body)


@router.get("/{trip_id}/members", response_model=list[MemberOut])
async def list_members(
    trip_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
) -> list[RowMapping]:
    return await trip_service.list_members(session, trip_id, user.id)


@router.post("/{trip_id}/members", status_code=201, response_model=MemberOut)
async def add_member(
    trip_id: UUID,
    body: MemberAdd,
    response: Response,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
) -> RowMapping:
    """Owner only. 201 when added; 200 when they were already a member."""
    member, created = await trip_service.add_member(
        session, trip_id, user.id, body.user_id
    )
    if not created:
        response.status_code = 200
    return member


@router.delete("/{trip_id}/members/{user_id}", status_code=204)
async def remove_member(
    trip_id: UUID,
    user_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
) -> Response:
    """Owner only; the owner can't be removed. The member's photos stay."""
    await trip_service.remove_member(session, trip_id, user.id, user_id)
    return Response(status_code=204)


@router.post("/{trip_id}/leave", status_code=204)
async def leave_trip(
    trip_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
) -> Response:
    """Members only; the owner deletes instead. Their photos stay."""
    await trip_service.leave_trip(session, trip_id, user.id)
    return Response(status_code=204)


@router.delete("/{trip_id}", status_code=204)
async def delete_trip(
    trip_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(require_dump_id),  # noqa: B008
    jobs: PhotoJobs = Depends(get_photo_jobs),  # noqa: B008
) -> Response:
    """Owner only: removes the album and every member's photos in it.

    The stored files are deleted afterwards; the database keeps their keys
    until that is done (TASK-87).
    """
    cleanup_id = await trip_service.delete_trip(session, trip_id, user.id)
    if cleanup_id is not None:
        await photo_outbox.send_cleanup(session, jobs, cleanup_id)
    return Response(status_code=204)
