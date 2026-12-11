"""Request and response bodies for the signed-in profile and Dump IDs."""

import re
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.entities import DUMP_ID_PATTERN


class DumpIdChoice(BaseModel):
    """Typed in any case; stored and shown lowercase."""

    model_config = ConfigDict(extra="forbid")
    dump_id: str = Field(max_length=64)

    @field_validator("dump_id")
    @classmethod
    def normalize(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(DUMP_ID_PATTERN, value, flags=re.ASCII):
            raise ValueError(
                "Use 3-20 lowercase letters, digits, '_' or '.', starting with a letter"
            )
        return value


class PublicUserOut(BaseModel):
    """What anyone signed in may see about another person: never the email."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dump_id: str
    display_name: str
    avatar_url: str | None
