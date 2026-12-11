"""The Celery worker and its scheduled jobs."""

import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
from celery.schedules import crontab

BACKEND = Path(__file__).resolve().parents[1]


def test_worker_starts_with_only_the_redis_url() -> None:
    """TASK-66: importing the worker must not need database or auth settings."""
    env = {
        "PATH": os.environ["PATH"],
        "REDIS_URL": "redis://broker.example:6379/0",
    }
    result = subprocess.run(  # noqa: S603 (fixed command, test only)
        [
            sys.executable,
            "-c",
            "from app.tasks import celery_app; print(celery_app.conf.broker_url)",
        ],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "redis://broker.example:6379/0"


def test_auth_cleanup_runs_daily(monkeypatch: pytest.MonkeyPatch) -> None:
    """TASK-70: the beat schedule runs the cleanup job once a day."""
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    celery_app = importlib.import_module("app.tasks").celery_app

    entry = celery_app.conf.beat_schedule["delete-stale-auth-rows"]
    assert entry["task"] == "app.tasks.cleanup.delete_stale_auth_rows"
    assert entry["schedule"] == crontab(hour=3, minute=17)
    assert entry["task"] in celery_app.tasks
