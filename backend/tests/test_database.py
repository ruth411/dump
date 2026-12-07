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
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import command
from app.models import Base

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)


@pytest_asyncio.fixture
async def database() -> AsyncIterator[AsyncConnection]:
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
                command.upgrade(config, "head")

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
        lambda conn: compare_metadata(MigrationContext.configure(conn), Base.metadata)
    )
    assert changes == []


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


@pytest.mark.parametrize("invalid_box", [None, {}, {"x": 0, "y": 0, "w": 2, "h": 1}])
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
    with pytest.raises(DBAPIError):
        async with database.begin_nested():
            await database.execute(
                faces.insert().values(
                    photo_id=photo_id,
                    bounding_box=invalid_box,
                    embedding=[0.0] * 512,
                    confidence=0.9,
                )
            )
