"""Celery application; photo-processing tasks belong to later milestones."""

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
}

# Register the jobs; they import celery_app from this module.
from app.tasks import cleanup  # noqa: E402, F401
