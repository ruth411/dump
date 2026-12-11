"""Opt-in integration checks against an isolated schema in PostgreSQL + pgvector."""

import os
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from conftest import schema_snapshot, seed_trip
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.schema import CreateSchema

from alembic import command
from app.models import Base

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL for PostgreSQL tests",
)


async def test_migration_matches_models(database: AsyncConnection) -> None:
    changes = await database.run_sync(
        lambda conn: compare_metadata(
            MigrationContext.configure(conn, opts={"compare_server_default": True}),
            Base.metadata,
        )
    )
    assert changes == []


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


def head_revision() -> str:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    return ScriptDirectory.from_config(config).get_current_head()


@pytest.mark.parametrize("database", ["0001"], indirect=True)
@pytest.mark.parametrize("already_renamed", [False, True])
async def test_upgrade_from_original_0001_preserves_rows(
    database: AsyncConnection,
    already_renamed: bool,
) -> None:
    user_id, trip_id = await seed_trip(database, invite_code="AbCd1234")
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
    ).scalar_one() == head_revision()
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


async def test_trip_date_range_constraint(database: AsyncConnection) -> None:
    user_id, _ = await seed_trip(database)
    values = dict(
        name="Invalid trip",
        date_start=date(2026, 12, 1),
        date_end=date(2026, 11, 30),
        created_by=user_id,
    )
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


@pytest.mark.parametrize("database", ["0002"], indirect=True)
async def test_upgrade_from_0002_preserves_users(database: AsyncConnection) -> None:
    """TASK-3: existing users survive 0003 and get no Apple ID."""
    user_id = uuid4()
    await database.execute(
        text(
            "INSERT INTO users (id, email, display_name) "
            "VALUES (:id, 'old@example.com', 'Old User')"
        ),
        {"id": user_id},
    )
    await database.commit()

    def upgrade(connection: Connection) -> None:
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    await database.run_sync(upgrade)
    await database.commit()
    row = (
        await database.execute(
            text("SELECT email, display_name, apple_sub FROM users WHERE id = :id"),
            {"id": user_id},
        )
    ).one()
    assert tuple(row) == ("old@example.com", "Old User", None)
    changes = await database.run_sync(
        lambda conn: compare_metadata(
            MigrationContext.configure(conn, opts={"compare_server_default": True}),
            Base.metadata,
        )
    )
    assert changes == []


@pytest.mark.parametrize("database", ["0003"], indirect=True)
async def test_upgrade_from_0003_leaves_dump_ids_unset(
    database: AsyncConnection,
) -> None:
    """TASK-60: existing users keep their rows and choose a Dump ID later."""
    user_id = uuid4()
    await database.execute(
        text("INSERT INTO users (id, display_name) VALUES (:id, 'Old User')"),
        {"id": user_id},
    )
    await database.commit()

    def upgrade(connection: Connection) -> None:
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    await database.run_sync(upgrade)
    await database.commit()
    dump_id = await database.scalar(
        text("SELECT dump_id FROM users WHERE id = :id"), {"id": user_id}
    )
    assert dump_id is None


@pytest.mark.parametrize(
    "dump_id", ["Sam_lee", "ab", "a" * 21, "1sam", "_sam", "sam-lee", "såm"]
)
async def test_database_rejects_malformed_dump_ids(
    database: AsyncConnection, dump_id: str
) -> None:
    """TASK-60: the format rule holds even for writes that skip the API."""
    with pytest.raises((IntegrityError, DBAPIError)):
        await database.execute(
            text("INSERT INTO users (id, display_name, dump_id) VALUES (:id, 'X', :d)"),
            {"id": uuid4(), "d": dump_id},
        )


async def test_database_keeps_dump_ids_unique(database: AsyncConnection) -> None:
    insert = text(
        "INSERT INTO users (id, display_name, dump_id) VALUES (:id, 'X', 'sam_lee')"
    )
    await database.execute(insert, {"id": uuid4()})
    with pytest.raises(IntegrityError):
        await database.execute(insert, {"id": uuid4()})


async def test_friendships_one_row_per_pair_and_never_yourself(
    database: AsyncConnection,
) -> None:
    """TASK-61: the database itself refuses duplicate or self friendships."""
    a, b = uuid4(), uuid4()
    for user_id, dump_id in [(a, "aaa"), (b, "bbb")]:
        await database.execute(
            text("INSERT INTO users (id, display_name, dump_id) VALUES (:id, 'X', :d)"),
            {"id": user_id, "d": dump_id},
        )
    insert = text(
        "INSERT INTO friendships (id, requester_id, addressee_id, status) "
        "VALUES (:id, :from, :to, 'pending')"
    )
    await database.execute(insert, {"id": uuid4(), "from": a, "to": b})
    for pair in [(b, a), (a, b), (a, a)]:
        with pytest.raises(IntegrityError):
            async with database.begin_nested():
                await database.execute(
                    insert, {"id": uuid4(), "from": pair[0], "to": pair[1]}
                )


@pytest.mark.parametrize(
    ("status", "accepted"),
    [("accepted", False), ("pending", True), ("blocked", False)],
)
async def test_friendship_status_matches_accepted_time(
    database: AsyncConnection, status: str, accepted: bool
) -> None:
    a, b = uuid4(), uuid4()
    for user_id, dump_id in [(a, "aaa"), (b, "bbb")]:
        await database.execute(
            text("INSERT INTO users (id, display_name, dump_id) VALUES (:id, 'X', :d)"),
            {"id": user_id, "d": dump_id},
        )
    with pytest.raises(IntegrityError):
        await database.execute(
            text(
                "INSERT INTO friendships "
                "(id, requester_id, addressee_id, status, accepted_at) "
                "VALUES (:id, :a, :b, :status, CASE WHEN :accepted THEN now() END)"
            ),
            {"id": uuid4(), "a": a, "b": b, "status": status, "accepted": accepted},
        )


@pytest.mark.parametrize("database", ["0007"], indirect=True)
async def test_upgrade_to_0008_keeps_trips_and_drops_invite_codes(
    database: AsyncConnection,
) -> None:
    """TASK-62: invite codes go; trips and members stay."""
    user_id, trip_id = await seed_trip(database, invite_code="AbCd1234")
    await database.commit()

    def upgrade(connection: Connection) -> None:
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "0008")

    await database.run_sync(upgrade)
    await database.commit()
    name = await database.scalar(
        text("SELECT name FROM trips WHERE id = :id"), {"id": trip_id}
    )
    assert name == "Trip"
    columns = await database.scalars(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'trips'"
        )
    )
    assert "invite_code" not in set(columns)
