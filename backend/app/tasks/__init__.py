"""Celery application: scheduled clean-up and photo jobs."""

from celery import Celery
from celery.schedules import crontab

from app.config import BrokerSettings

# Only the broker address is needed to start; jobs read other settings when run.
celery_app = Celery("dump", broker=str(BrokerSettings().redis_url))
celery_app.conf.update(
    accept_content=["json"],
    task_serializer="json",
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
)
celery_app.conf.beat_schedule = {
    "delete-stale-auth-rows": {
        "task": "app.tasks.cleanup.delete_stale_auth_rows",
        "schedule": crontab(hour=3, minute=17),
    },
    # Photo jobs never sent, or lost, are sent again (TASK-87).
    "send-pending-photo-jobs": {
        "task": "app.tasks.photos.send_pending_photo_jobs",
        "schedule": 60.0,
    },
}

# Register the jobs; they import celery_app from this module.
from app.tasks import cleanup, photos  # noqa: E402, F401
