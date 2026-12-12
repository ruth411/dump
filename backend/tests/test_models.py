import hashlib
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
        "refresh_tokens",
        "sign_in_nonces",
        "friendships",
        "storage_cleanups",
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


def test_pyjwt_floor_is_the_tested_version() -> None:
    """TASK-69: 2.15 adds the cooldown on refetching keys for unknown key IDs."""
    backend = Path(__file__).resolve().parents[1]
    pins = (backend / "requirements.txt").read_text().splitlines()
    assert "PyJWT[crypto]>=2.15,<3" in pins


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
    assert "RENAME CONSTRAINT uq_trip_members_trip_id" in output.getvalue()
    assert "TO uq_trip_members_trip_id_user_id" in output.getvalue()


def test_published_initial_migration_is_unchanged() -> None:
    path = (
        Path(__file__).resolve().parents[1] / "alembic/versions/0001_initial_schema.py"
    )
    assert hashlib.sha256(path.read_bytes()).hexdigest() == (
        "f20fef66916132ad2458c7f6730b5ec2b7ecb203fe26161f619db61b3f9ac91d"
    )


def test_existing_0001_receives_forward_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    command.upgrade(
        Config(str(backend / "alembic.ini"), output_buffer=output),
        "0001:head",
        sql=True,
    )
    sql = output.getvalue()
    assert "ALTER TABLE trip_members" in sql
    assert "CASE WHEN jsonb_typeof(bounding_box)" in sql
    assert "UPDATE alembic_version SET version_num='0002'" in sql
    assert "DROP TABLE" not in sql


def test_apple_sign_in_migration_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """TASK-3: 0003 adds the Apple ID and refresh tokens without dropping data."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    command.upgrade(
        Config(str(backend / "alembic.ini"), output_buffer=output),
        "0002:head",
        sql=True,
    )
    sql = output.getvalue()
    assert "ADD COLUMN apple_sub" in sql
    assert "CREATE TABLE refresh_tokens" in sql
    assert "ALTER COLUMN email DROP NOT NULL" in sql
    assert "UPDATE alembic_version SET version_num='0003'" in sql
    assert "DROP TABLE" not in sql


def test_dump_id_migration_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """TASK-60: 0004 adds an optional, unique, checked Dump ID column."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    command.upgrade(
        Config(str(backend / "alembic.ini"), output_buffer=output),
        "0003:0004",
        sql=True,
    )
    sql = output.getvalue()
    assert "ADD COLUMN dump_id VARCHAR(20)" in sql
    assert "uq_users_dump_id" in sql
    assert "ck_users_dump_id_format" in sql
    assert "UPDATE alembic_version SET version_num='0004'" in sql
    assert "DROP" not in sql


def test_refresh_grace_migration_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """TASK-72: 0005 records when a refresh token was rotated."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    command.upgrade(
        Config(str(backend / "alembic.ini"), output_buffer=output),
        "0004:0005",
        sql=True,
    )
    sql = output.getvalue()
    assert (
        "ALTER TABLE refresh_tokens ADD COLUMN rotated_at TIMESTAMP WITH TIME ZONE"
        in sql
    )
    assert "UPDATE alembic_version SET version_num='0005'" in sql
    assert "DROP" not in sql


def test_sign_in_nonce_migration_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """TASK-71: 0006 stores server-issued sign-in nonces (hashes only)."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    command.upgrade(
        Config(str(backend / "alembic.ini"), output_buffer=output),
        "0005:0006",
        sql=True,
    )
    sql = output.getvalue()
    assert "CREATE TABLE sign_in_nonces" in sql
    assert "UPDATE alembic_version SET version_num='0006'" in sql
    assert "DROP" not in sql


def test_friendships_migration_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """TASK-61: 0007 adds the friendships table."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    command.upgrade(
        Config(str(backend / "alembic.ini"), output_buffer=output),
        "0006:0007",
        sql=True,
    )
    sql = output.getvalue()
    assert "CREATE TABLE friendships" in sql
    assert "uq_friendships_pair" in sql
    assert "UPDATE alembic_version SET version_num='0007'" in sql
    assert "DROP" not in sql


def test_remove_invite_codes_migration_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """TASK-62: 0008 drops invite codes and nothing else."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    backend = Path(__file__).resolve().parents[1]
    output = StringIO()
    command.upgrade(
        Config(str(backend / "alembic.ini"), output_buffer=output),
        "0007:0008",
        sql=True,
    )
    sql = output.getvalue()
    assert "DROP INDEX uq_trips_invite_code_lower" in sql
    assert "ALTER TABLE trips DROP COLUMN invite_code" in sql
    assert "DROP TABLE" not in sql
    assert "UPDATE alembic_version SET version_num='0008'" in sql
