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
