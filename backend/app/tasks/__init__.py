"""Celery application; photo-processing tasks belong to later milestones."""

from celery import Celery

from app.config import Settings

celery_app = Celery("dump", broker=str(Settings().redis_url))
celery_app.conf.update(
    accept_content=["json"],
    task_serializer="json",
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
)
