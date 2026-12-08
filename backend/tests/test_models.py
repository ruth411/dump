from io import StringIO
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy.orm import configure_mappers

from alembic import command
from app.models import Base, FaceDetection, Trip, TripMember


def test_source_entities_and_relationships() -> None:
    configure_mappers()
    assert set(Base.metadata.tables) == {
        "users",
        "trips",
        "trip_members",
        "photos",
        "face_detections",
        "face_clusters",
        "duplicate_groups",
    }
    assert FaceDetection.__table__.c.embedding.type.dim == 512
    assert Trip.members.property.mapper.class_ is TripMember
    assert "delete" not in Trip.members.property.cascade
    for table in Base.metadata.tables.values():
        for fk in table.foreign_keys:
            assert fk.ondelete != "CASCADE"


def test_initial_migration_generates_postgres_sql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    config = Config(str(backend / "alembic.ini"), output_buffer=output)
    command.upgrade(config, "head", sql=True)
    sql = output.getvalue()
    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql
    assert "VECTOR(512)" in sql
    for table in Base.metadata.tables:
        assert f"CREATE TABLE {table}" in sql
    assert "lower(invite_code)" in sql
    assert "ALTER TABLE trips ADD CONSTRAINT" in sql
    assert "ALTER TABLE face_clusters ADD CONSTRAINT" in sql
    assert "DROP TABLE" not in sql


def test_offline_migration_needs_only_database_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """TASK-47: migrations must not depend on the Celery broker URL."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    monkeypatch.delenv("REDIS_URL", raising=False)
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    config = Config(str(backend / "alembic.ini"), output_buffer=output)
    command.upgrade(config, "head", sql=True)
    assert "CREATE TABLE users" in output.getvalue()


def test_alembic_floor_supports_path_separator() -> None:
    """TASK-48: alembic.ini uses path_separator, added in Alembic 1.16."""
    backend = Path(__file__).resolve().parents[1]
    assert "path_separator" in (backend / "alembic.ini").read_text()
    pins = (backend / "requirements.txt").read_text().splitlines()
    assert "alembic>=1.16,<2" in pins


def test_trip_member_unique_constraint_names_both_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TASK-52: the composite unique constraint names every column it covers."""
    constraint = next(
        c
        for c in TripMember.__table__.constraints
        if c.name and c.name.startswith("uq_")
    )
    assert constraint.name == "uq_trip_members_trip_id_user_id"
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    command.upgrade(
        Config(str(backend / "alembic.ini"), output_buffer=output), "head", sql=True
    )
    assert "CONSTRAINT uq_trip_members_trip_id_user_id UNIQUE" in output.getvalue()
