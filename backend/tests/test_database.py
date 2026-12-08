"""Opt-in integration checks against an isolated schema in PostgreSQL + pgvector."""

import os
from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import command
from app.models import Base

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)


@pytest_asyncio.fixture
async def database(request: pytest.FixtureRequest) -> AsyncIterator[AsyncConnection]:
    engine = create_async_engine(os.environ["TEST_DATABASE_URL"])
    schema = "test_dump_" + uuid4().hex
    async with engine.connect() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await connection.execute(CreateSchema(schema))
        await connection.execute(
            text("SELECT set_config('search_path', :path, false)"),
            {"path": f"{schema}, public"},
        )
        await connection.commit()
        try:
            connection.dialect.default_schema_name = schema
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))

            def migrate(sync_connection: Connection) -> None:
                config.attributes["connection"] = sync_connection
                command.upgrade(config, getattr(request, "param", "head"))

            await connection.run_sync(migrate)
            await connection.commit()
            yield connection
        finally:
            await connection.rollback()
            await connection.execute(DropSchema(schema, cascade=True))
            await connection.commit()
    await engine.dispose()


async def test_migration_matches_models(database: AsyncConnection) -> None:
    changes = await database.run_sync(
        lambda conn: compare_metadata(
            MigrationContext.configure(conn, opts={"compare_server_default": True}),
            Base.metadata,
        )
    )
    assert changes == []


SCHEMA_SNAPSHOT = text(
    """
    SELECT 'constraint', rel.relname || '.' || con.conname,
           pg_get_constraintdef(con.oid)
    FROM pg_constraint con
    JOIN pg_class rel ON rel.oid = con.conrelid
    WHERE con.connamespace = to_regnamespace(:schema) AND con.contype = 'c'
    UNION ALL
    SELECT 'default', table_name || '.' || column_name, column_default
    FROM information_schema.columns
    WHERE table_schema = :schema AND column_default IS NOT NULL
    """
)


async def schema_snapshot(connection: AsyncConnection, schema: str) -> set[tuple]:
    rows = await connection.execute(SCHEMA_SNAPSHOT, {"schema": schema})
    return {tuple(row) for row in rows}


async def test_migration_checks_and_defaults_match_models(
    database: AsyncConnection,
) -> None:
    """TASK-50: compare_metadata ignores CHECK constraints; compare them here."""
    migrated = database.dialect.default_schema_name
    from_models = "test_dump_models_" + uuid4().hex
    await database.execute(CreateSchema(from_models))
    await database.execute(
        text("SELECT set_config('search_path', :path, true)"),
        {"path": f"{from_models}, public"},
    )
    try:
        await database.run_sync(
            lambda conn: Base.metadata.create_all(conn, checkfirst=False)
        )
        assert await schema_snapshot(database, migrated) == await schema_snapshot(
            database, from_models
        )
    finally:
        await database.rollback()


async def seed_trip(database: AsyncConnection) -> tuple[UUID, UUID]:
    user_id, trip_id = uuid4(), uuid4()
    await database.execute(
        Base.metadata.tables["users"]
        .insert()
        .values(id=user_id, email="member@example.com", display_name="Member")
    )
    await database.execute(
        Base.metadata.tables["trips"]
        .insert()
        .values(
            id=trip_id,
            name="Trip",
            date_start=date(2026, 12, 1),
            date_end=date(2026, 12, 2),
            invite_code="AbCd1234",
            created_by=user_id,
        )
    )
    return user_id, trip_id


@pytest.mark.parametrize("database", ["0001"], indirect=True)
@pytest.mark.parametrize("already_renamed", [False, True])
async def test_upgrade_from_original_0001_preserves_rows(
    database: AsyncConnection,
    already_renamed: bool,
) -> None:
    user_id, trip_id = await seed_trip(database)
    members = Base.metadata.tables["trip_members"]
    await database.execute(members.insert().values(trip_id=trip_id, user_id=user_id))
    if already_renamed:
        await database.execute(
            text(
                "ALTER TABLE trip_members RENAME CONSTRAINT uq_trip_members_trip_id "
                "TO uq_trip_members_trip_id_user_id"
            )
        )
    await database.commit()

    def upgrade(connection: Connection) -> None:
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    await database.run_sync(upgrade)
    await database.commit()
    assert (
        await database.execute(text("SELECT version_num FROM alembic_version"))
    ).scalar_one() == "0002"
    row = (await database.execute(members.select())).one()
    assert (row.user_id, row.trip_id, row.role) == (user_id, trip_id, "member")
    snapshot = await schema_snapshot(database, database.dialect.default_schema_name)
    assert any(
        "CASE" in value
        for kind, name, value in snapshot
        if name.endswith("bounding_box")
    )
    constraints = await database.execute(
        text(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'trip_members'::regclass "
            "AND contype = 'u'"
        )
    )
    assert constraints.scalars().all() == ["uq_trip_members_trip_id_user_id"]
    changes = await database.run_sync(
        lambda conn: compare_metadata(
            MigrationContext.configure(conn, opts={"compare_server_default": True}),
            Base.metadata,
        )
    )
    assert changes == []


@pytest.mark.parametrize(
    "change",
    [
        {"invite_code": "aBcD1234"},
        {"invite_code": "bad-code"},
        {"date_end": date(2026, 11, 30)},
    ],
)
async def test_trip_constraints(database: AsyncConnection, change: dict) -> None:
    user_id, _ = await seed_trip(database)
    values = dict(
        name="Invalid trip",
        date_start=date(2026, 12, 1),
        date_end=date(2026, 12, 2),
        invite_code="Other123",
        created_by=user_id,
    )
    values.update(change)
    with pytest.raises(DBAPIError):
        async with database.begin_nested():
            await database.execute(
                Base.metadata.tables["trips"].insert().values(**values)
            )


async def test_membership_uniqueness_and_restricted_deletion(
    database: AsyncConnection,
) -> None:
    user_id, trip_id = await seed_trip(database)
    table = Base.metadata.tables["trip_members"]
    await database.execute(table.insert().values(trip_id=trip_id, user_id=user_id))
    with pytest.raises(DBAPIError):
        async with database.begin_nested():
            await database.execute(
                table.insert().values(trip_id=trip_id, user_id=user_id)
            )
    with pytest.raises(DBAPIError):
        async with database.begin_nested():
            await database.execute(
                Base.metadata.tables["trips"]
                .delete()
                .where(Base.metadata.tables["trips"].c.id == trip_id)
            )


@pytest.mark.parametrize(
    "invalid_box",
    [
        None,
        {},
        {"x": 0, "y": 0, "w": 2, "h": 1},
        {"x": "abc", "y": 0, "w": 0.5, "h": 0.5},
        {"x": "0.1", "y": 0, "w": 0.5, "h": 0.5},
    ],
)
async def test_face_bounds_and_vector_round_trip(
    database: AsyncConnection,
    invalid_box: dict | None,
) -> None:
    user_id, trip_id = await seed_trip(database)
    photo_id = uuid4()
    await database.execute(
        Base.metadata.tables["photos"]
        .insert()
        .values(
            id=photo_id,
            trip_id=trip_id,
            uploaded_by=user_id,
            s3_key="original.jpg",
            thumbnail_s3_key="thumbnail.jpg",
            phash="0" * 16,
            dhash="0" * 16,
            width=100,
            height=100,
            file_size_bytes=1000,
        )
    )
    faces = Base.metadata.tables["face_detections"]
    await database.execute(
        faces.insert().values(
            photo_id=photo_id,
            bounding_box={"x": 0, "y": 0, "w": 1, "h": 1},
            embedding=[0.0] * 512,
            confidence=0.9,
        )
    )
    vector = (await database.execute(faces.select())).one().embedding
    assert len(vector) == 512
    assert all(value == 0.0 for value in vector)
    # TASK-49: malformed boxes must be a CHECK violation, never a cast DataError.
    expected = DBAPIError if invalid_box is None else IntegrityError
    with pytest.raises(expected):
        async with database.begin_nested():
            await database.execute(
                faces.insert().values(
                    photo_id=photo_id,
                    bounding_box=invalid_box,
                    embedding=[0.0] * 512,
                    confidence=0.9,
                )
            )
