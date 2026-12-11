"""Friend requests and the friends list (TASK-61)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.users import PublicUserOut


class FriendRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dump_id: str = Field(min_length=1, max_length=64)


class FriendRequestOut(BaseModel):
    """A pending request, or the friendship it became."""

    id: UUID
    status: Literal["pending", "accepted"]
    from_user: PublicUserOut
    to_user: PublicUserOut
    created_at: datetime
    accepted_at: datetime | None


class FriendRequestsOut(BaseModel):
    incoming: list[FriendRequestOut]
    outgoing: list[FriendRequestOut]


class FriendOut(BaseModel):
    user: PublicUserOut
    since: datetime
