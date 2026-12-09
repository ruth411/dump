"""Trip data validation without external services."""

import pytest
from pydantic import ValidationError

from app.schemas.trips import JoinRequest, TripCreate


def test_trip_name_is_trimmed_and_dates_are_ordered() -> None:
    trip = TripCreate(
        name="  Summer trip  ", date_start="2026-06-01", date_end="2026-06-03"
    )
    assert trip.name == "Summer trip"
    for change in [{"name": "   "}, {"date_end": "2026-05-31"}]:
        with pytest.raises(ValidationError):
            TripCreate(**(trip.model_dump() | change))


def test_join_code_is_normalized_and_rejects_bad_format() -> None:
    assert JoinRequest(invite_code="abCD1234").invite_code == "ABCD1234"
    for value in ["short", "abcd-123", "あいうえおかきく", "abcd12345"]:
        with pytest.raises(ValidationError):
            JoinRequest(invite_code=value)


def test_create_rejects_client_supplied_ownership() -> None:
    with pytest.raises(ValidationError):
        TripCreate(
            name="Trip",
            date_start="2026-06-01",
            date_end="2026-06-03",
            created_by="someone-else",
        )
