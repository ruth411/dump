"""Where each photo's files are stored, by rule (TASK-6, TASK-8, TASK-89)."""

from uuid import UUID


def original_key(trip_id: UUID, photo_id: UUID) -> str:
    return f"trips/{trip_id}/photos/{photo_id}/original"


def thumbnail_key(trip_id: UUID, photo_id: UUID) -> str:
    return f"trips/{trip_id}/photos/{photo_id}/thumbnail.jpg"
