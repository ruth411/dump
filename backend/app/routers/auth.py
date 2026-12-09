"""Sign in with Apple, refresh and logout. Logic lives in app.services."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.database import get_session
from app.dependencies import get_apple_verifier, get_settings
from app.schemas.auth import (
    AppleSignInRequest,
    RefreshRequest,
    TokenResponse,
    UserOut,
)
from app.services import auth_service
from app.services.apple import (
    AppleKeysUnavailable,
    AppleTokenVerifier,
    InvalidAppleToken,
)
from app.services.auth_service import InvalidRefreshToken, TokenPair

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _response(pair: TokenPair) -> TokenResponse:
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        expires_in=pair.expires_in,
        user=UserOut.model_validate(pair.user),
    )


def _rejected(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail=detail)


@router.post("/apple", response_model=TokenResponse)
async def sign_in_with_apple(
    body: AppleSignInRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
    verifier: AppleTokenVerifier = Depends(get_apple_verifier),  # noqa: B008
) -> TokenResponse:
    try:
        identity = await verifier.verify(body.identity_token, body.nonce)
    except InvalidAppleToken:
        raise _rejected("Invalid Apple sign-in") from None
    except AppleKeysUnavailable:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="Apple sign-in unavailable"
        ) from None
    name = body.full_name.display_name() if body.full_name else None
    pair = await auth_service.sign_in_with_apple(
        session, identity, name, settings.jwt_secret.get_secret_value()
    )
    return _response(pair)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    body: RefreshRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> TokenResponse:
    try:
        pair = await auth_service.refresh(
            session, body.refresh_token, settings.jwt_secret.get_secret_value()
        )
    except InvalidRefreshToken:
        raise _rejected("Invalid refresh token") from None
    return _response(pair)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    body: RefreshRequest,
    session: AsyncSession = Depends(get_session),  # noqa: B008
) -> Response:
    await auth_service.logout(session, body.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
