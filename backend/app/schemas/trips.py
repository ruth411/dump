"""Validated trip requests and public trip/member responses."""

from datetime import date, datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TripCreate(BaseModel):
    """Create trip metadata; cover photos can be assigned after upload."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10_000)
    date_start: date
    date_end: date

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        """Reject names containing only whitespace."""
        value = value.strip()
        if not value:
            raise ValueError("Trip name cannot be blank")
        return value

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        """Validate the date range before writing to the database."""
        if self.date_end < self.date_start:
            raise ValueError("End date must be on or after start date")
        return self


class TripUpdate(BaseModel):
    """PATCH: only the fields sent change (TASK-58).

    description and cover_photo_id may be sent as null to clear them; name and
    dates may not. The service checks the date order against saved values.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10_000)
    date_start: date | None = None
    date_end: date | None = None
    cover_photo_id: UUID | None = None

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str | None) -> str | None:
        return None if value is None else TripCreate.trim_name(value)

    @model_validator(mode="after")
    def required_fields_not_null(self) -> Self:
        for name in ("name", "date_start", "date_end"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class TripOut(BaseModel):
    """Trip details visible to members; plain fields, no input rules (TASK-57)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str | None
    date_start: date
    date_end: date
    cover_photo_id: UUID | None
    created_by: UUID
    created_at: datetime


class MemberAdd(BaseModel):
    """The owner adds one of their friends (TASK-62)."""

    model_config = ConfigDict(extra="forbid")
    user_id: UUID


class MemberOut(BaseModel):
    """Member profile without private email or authentication information."""

    user_id: UUID
    dump_id: str | None
    display_name: str
    avatar_url: str | None
    role: str
    joined_at: datetime
