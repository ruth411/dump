"""The signed-in profile, choosing a Dump ID, and finding people by one."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.dependencies import get_current_user
from app.models import User
from app.schemas.auth import UserOut
from app.schemas.users import DumpIdChoice, PublicUserOut
from app.services import user_service

router = APIRouter(prefix="/api/v1", tags=["users"])


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)) -> User:  # noqa: B008
    return user


@router.put("/me/dump-id", response_model=UserOut)
async def choose_dump_id(
    body: DumpIdChoice,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
) -> User:
    try:
        return await user_service.choose_dump_id(session, user.id, body.dump_id)
    except user_service.DumpIdTaken:
        raise HTTPException(status.HTTP_409_CONFLICT, "Dump ID is taken") from None
    except user_service.DumpIdAlreadyChosen:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Dump ID already chosen"
        ) from None


@router.get("/users/by-dump-id/{dump_id}", response_model=PublicUserOut)
async def find_by_dump_id(
    dump_id: str,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    _: User = Depends(get_current_user),  # noqa: B008
) -> User:
    found = await user_service.find_by_dump_id(session, dump_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No one has that Dump ID")
    return found
