"""Authenticated trip management routes."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.dependencies import get_current_user
from app.models import Trip, User
from app.schemas.trips import JoinRequest, MemberOut, TripCreate, TripOut, TripUpdate
from app.services import trip_service

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


@router.post("", status_code=201, response_model=TripOut)
async def create_trip(
    body: TripCreate,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
) -> Trip:
    return await trip_service.create_trip(session, user.id, body)


@router.get("", response_model=list[TripOut])
async def list_trips(
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[Trip]:
    return await trip_service.list_trips(session, user.id)


@router.get("/{trip_id}", response_model=TripOut)
async def get_trip(
    trip_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
) -> Trip:
    return await trip_service.get_trip(session, trip_id, user.id)


@router.put("/{trip_id}", response_model=TripOut)
async def update_trip(
    trip_id: UUID,
    body: TripUpdate,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
) -> Trip:
    return await trip_service.update_trip(session, trip_id, user.id, body)


@router.post("/{trip_id}/join", response_model=TripOut)
async def join_trip(
    trip_id: UUID,
    body: JoinRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
) -> Trip:
    return await trip_service.join_trip(session, trip_id, user.id, body.invite_code)


@router.get("/{trip_id}/members", response_model=list[MemberOut])
async def list_members(
    trip_id: UUID,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[RowMapping]:
    return await trip_service.list_members(session, trip_id, user.id)
