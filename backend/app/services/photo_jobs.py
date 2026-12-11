"""Background work about photos, sent to the Celery worker (TASK-6)."""

from typing import Protocol
from uuid import UUID

PROCESS_PHOTO = "app.tasks.photos.process_photo"
DELETE_PHOTO_FILES = "app.tasks.photos.delete_photo_files"


class PhotoJobs(Protocol):
    def process(self, photo_id: UUID) -> None:
        """Fingerprints, metadata, thumbnail and duplicates for a new photo."""

    def delete_files(self, keys: list[str]) -> None:
        """Remove stored files, retrying until storage answers."""


class CeleryPhotoJobs:
    """Queues jobs by name, so the API never imports the worker's code."""

    def process(self, photo_id: UUID) -> None:
        from app.tasks import celery_app

        celery_app.send_task(PROCESS_PHOTO, args=[str(photo_id)])

    def delete_files(self, keys: list[str]) -> None:
        from app.tasks import celery_app

        celery_app.send_task(DELETE_PHOTO_FILES, args=[keys])
