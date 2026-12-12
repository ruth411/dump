"""Shared PostgreSQL fixtures: each test gets an isolated, migrated schema."""

import hashlib
import io
import os
import time
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
import pytest_asyncio
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import command
from app.config import Settings
from app.database import get_session
from app.dependencies import get_photo_jobs, get_storage
from app.main import create_app
from app.models import User
from app.services.tokens import create_access_token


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


async def seed_trip(
    database: AsyncConnection, invite_code: str | None = None
) -> tuple[UUID, UUID]:
    """A user and their trip. Pass invite_code for schemas before 0008."""
    user_id, trip_id = uuid4(), uuid4()
    await database.execute(
        text(
            "INSERT INTO users (id, email, display_name) "
            "VALUES (:id, 'member@example.com', 'Member')"
        ),
        {"id": user_id},
    )
    columns = "id, name, date_start, date_end, created_by"
    values = ":id, 'Trip', :start, :end, :user"
    if invite_code is not None:
        columns, values = columns + ", invite_code", values + ", :code"
    await database.execute(
        text(f"INSERT INTO trips ({columns}) VALUES ({values})"),  # noqa: S608
        {
            "id": trip_id,
            "start": date(2026, 12, 1),
            "end": date(2026, 12, 2),
            "user": user_id,
            "code": invite_code,
        },
    )
    return user_id, trip_id


# Fake Apple: tests sign identity tokens with a local RSA key, never Apple's.
TEST_BUNDLE_ID = "com.example.dump"
TEST_NONCE = "n-1"


@pytest.fixture(scope="session")
def apple_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_apple_token(key: rsa.RSAPrivateKey, **overrides: object) -> str:
    """Sign Apple-shaped identity-token claims; overrides replace or drop (None)."""
    now = int(time.time())
    claims: dict[str, object] = {
        "iss": "https://appleid.apple.com",
        "aud": TEST_BUNDLE_ID,
        "sub": "apple-sub-1",
        "email": "a@privaterelay.appleid.com",
        "email_verified": True,
        "nonce": hashlib.sha256(TEST_NONCE.encode()).hexdigest(),
        "iat": now,
        "exp": now + 300,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})


@pytest_asyncio.fixture
async def session_factory(
    database: AsyncConnection,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions on their own connections inside the test schema; real commits."""
    schema = database.dialect.default_schema_name
    await database.commit()
    engine = create_async_engine(
        os.environ["TEST_DATABASE_URL"],
        connect_args={"server_settings": {"search_path": f"{schema}, public"}},
    )
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


# Signed-in HTTP tests: a real app on the test schema, with tokens we mint.
TEST_JWT_SECRET = "s" * 32


def auth_headers(user_id: UUID) -> dict[str, str]:
    token = create_access_token(user_id, TEST_JWT_SECRET, datetime.now(UTC))
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def api(
    session_factory: async_sessionmaker[AsyncSession],
    storage: "MemoryStorage",
    jobs: "RecordedJobs",
) -> AsyncIterator[httpx.AsyncClient]:
    settings = Settings(
        _env_file=None,
        database_url=os.environ["TEST_DATABASE_URL"],
        redis_url="redis://localhost:6379/0",
        jwt_secret=TEST_JWT_SECRET,
        apple_bundle_id=TEST_BUNDLE_ID,
        s3_bucket="dump-test",
        s3_access_key="test-access",
        s3_secret_key="test-secret",
    )
    app = create_app(settings)

    async def session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as value:
            yield value

    app.dependency_overrides[get_session] = session
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_photo_jobs] = lambda: jobs
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as value:
            yield value


async def add_users(
    session_factory: async_sessionmaker[AsyncSession], *dump_ids: str | None
) -> list[UUID]:
    """Users named after their Dump ID (None: no Dump ID yet)."""
    users = [User(display_name=d or "New", dump_id=d) for d in dump_ids]
    async with session_factory() as session:
        session.add_all(users)
        await session.commit()
    return [user.id for user in users]


# Photo storage and background jobs: in-memory stand-ins for S3 and Celery.
class MemoryStorage:
    """Implements PhotoStorage in memory."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    def get(self, key: str) -> bytes:
        return self.objects[key][0]

    def delete(self, keys: list[str]) -> None:
        for key in keys:
            self.objects.pop(key, None)


class RecordedJobs:
    """Implements PhotoJobs by remembering what would have been queued.

    Set `broken` to make publishing fail, as when Redis is down.
    """

    def __init__(self) -> None:
        self.processed: list[UUID] = []
        self.cleanups: list[UUID] = []
        self.broken = False

    def process(self, photo_id: UUID) -> None:
        if self.broken:
            raise ConnectionError("broker down")
        self.processed.append(photo_id)

    def delete_files(self, cleanup_id: UUID) -> None:
        if self.broken:
            raise ConnectionError("broker down")
        self.cleanups.append(cleanup_id)


async def cleanup_keys(
    sessions: async_sessionmaker[AsyncSession], ids: list[UUID] | None = None
) -> set[str]:
    """Keys waiting in storage clean-ups (all, or the given ones)."""
    from sqlalchemy import select

    from app.models import StorageCleanup

    query = select(StorageCleanup)
    if ids is not None:
        query = query.where(StorageCleanup.id.in_(ids))
    async with sessions() as session:
        return {key for row in await session.scalars(query) for key in row.keys}


@pytest.fixture
def storage() -> MemoryStorage:
    return MemoryStorage()


@pytest.fixture
def jobs() -> RecordedJobs:
    return RecordedJobs()


def image_bytes(
    size: tuple[int, int] = (40, 20),
    fmt: str = "JPEG",
    color: str | tuple[int, int, int] = "red",
    exif: dict[int, object] | None = None,
    gps: dict[int, object] | None = None,
) -> bytes:
    """A small real image; exif tags go in the Exif IFD unless < 0x8000."""
    from PIL import Image

    image = Image.new("RGB", size, color)
    data = Image.Exif()
    for tag, value in (exif or {}).items():
        if tag < 0x8000:
            data[tag] = value
        else:
            data.get_ifd(0x8769)[tag] = value
    if gps:
        data.get_ifd(0x8825).update(gps)
    out = io.BytesIO()
    image.save(out, format=fmt, exif=data.tobytes())
    return out.getvalue()
