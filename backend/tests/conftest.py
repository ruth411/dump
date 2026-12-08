"""Shared PostgreSQL fixtures: each test gets an isolated, migrated schema."""

import os
from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import command
from app.models import Base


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
