"""Request and response bodies for /api/v1/auth."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FullName(BaseModel):
    """Apple gives the name to the app on first sign-in only, never in the token."""

    given_name: str | None = Field(default=None, max_length=100)
    family_name: str | None = Field(default=None, max_length=100)

    def display_name(self) -> str | None:
        parts = (self.given_name or "", self.family_name or "")
        return " ".join(part.strip() for part in parts if part.strip()) or None


class AppleSignInRequest(BaseModel):
    identity_token: str = Field(min_length=1, max_length=10_000)
    # The raw nonce from POST /auth/nonce that the app passed to Apple; Apple's
    # token holds its SHA-256. Single use.
    nonce: str = Field(min_length=1, max_length=256)
    full_name: FullName | None = None


class NonceResponse(BaseModel):
    nonce: str
    expires_in: int


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str | None
    display_name: str
    avatar_url: str | None
    # TASK-60: null until chosen; the app asks for one before albums and friends.
    dump_id: str | None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 (token kind, not a secret)
    expires_in: int
    user: UserOut
