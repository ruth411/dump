"""Shared request dependencies."""

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.database import get_session
from app.models import User
from app.services.apple import AppleTokenVerifier
from app.services.photo_jobs import PhotoJobs
from app.services.storage import PhotoStorage
from app.services.tokens import InvalidAccessToken, decode_access_token

_bearer = HTTPBearer(auto_error=False)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_apple_verifier(request: Request) -> AppleTokenVerifier:
    return request.app.state.apple_verifier


def get_storage(request: Request) -> PhotoStorage:
    return request.app.state.storage


def get_photo_jobs(request: Request) -> PhotoJobs:
    return request.app.state.photo_jobs


def unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not signed in",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),  # noqa: B008
    session: AsyncSession = Depends(get_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> User:
    """The signed-in user from a Bearer access token, or 401."""
    if credentials is None:
        raise unauthorized()
    try:
        user_id = decode_access_token(
            credentials.credentials, settings.jwt_secret.get_secret_value()
        )
    except InvalidAccessToken:
        raise unauthorized() from None
    user = await session.get(User, user_id)
    if user is None:
        raise unauthorized()
    return user


async def require_dump_id(
    user: User = Depends(get_current_user),  # noqa: B008
) -> User:
    """The signed-in user, or 403 until they choose a Dump ID (TASK-60)."""
    if user.dump_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Choose a Dump ID first")
    return user
