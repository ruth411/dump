"""Background work about photos, sent to the Celery worker (TASK-6)."""

from typing import Protocol
from uuid import UUID

PROCESS_PHOTO = "app.tasks.photos.process_photo"
DELETE_PHOTO_FILES = "app.tasks.photos.delete_photo_files"
SEND_PENDING_PHOTO_JOBS = "app.tasks.photos.send_pending_photo_jobs"
# Fail fast when Redis is down; the sweep sends it later (TASK-87).
_QUICK = {"retry": True, "retry_policy": {"max_retries": 1, "interval_start": 0.2}}


class PhotoJobs(Protocol):
    def process(self, photo_id: UUID) -> None:
        """Fingerprints, metadata, thumbnail and duplicates for a new photo."""

    def delete_files(self, cleanup_id: UUID) -> None:
        """Delete the files a storage clean-up row lists, then the row."""


class CeleryPhotoJobs:
    """Queues jobs by name, so the API never imports the worker's code."""

    def process(self, photo_id: UUID) -> None:
        from app.tasks import celery_app

        celery_app.send_task(PROCESS_PHOTO, args=[str(photo_id)], **_QUICK)

    def delete_files(self, cleanup_id: UUID) -> None:
        from app.tasks import celery_app

        celery_app.send_task(DELETE_PHOTO_FILES, args=[str(cleanup_id)], **_QUICK)
