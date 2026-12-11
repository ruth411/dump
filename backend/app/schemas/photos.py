"""Photo upload replies (TASK-6)."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class UploadedPhoto(BaseModel):
    id: UUID
    status: Literal["processing", "ready", "failed"]


class UploadResult(BaseModel):
    """One per file sent, in the order sent."""

    filename: str
    # accepted: a new photo; already_uploaded: this person sent these exact
    # bytes to this album before, so a retry is safe; rejected: see error.
    outcome: Literal["accepted", "already_uploaded", "rejected"]
    photo: UploadedPhoto | None = None
    error: str | None = None


class UploadResponse(BaseModel):
    results: list[UploadResult]
