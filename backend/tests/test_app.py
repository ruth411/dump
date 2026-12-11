from pathlib import Path

import httpx
import pytest
import yaml
from fastapi import Depends
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, StorageSettings
from app.database import get_session
from app.main import create_app


def settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://localhost/dump_test",
        redis_url="redis://localhost:6379/0",
        jwt_secret="x" * 32,
        apple_bundle_id="com.example.dump",
        s3_bucket="dump-test",
        s3_access_key="test-access",
        s3_secret_key="test-secret",
    )


async def test_health_and_openapi_without_database_connection() -> None:
    app = create_app(settings())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/health")
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}
            schema = (await client.get("/openapi.json")).json()
            assert set(schema["paths"]) == {
                "/health",
                "/api/v1/auth/nonce",
                "/api/v1/auth/apple",
                "/api/v1/auth/refresh",
                "/api/v1/auth/logout",
                "/api/v1/trips",
                "/api/v1/trips/{trip_id}",
                "/api/v1/trips/{trip_id}/members/{user_id}",
                "/api/v1/trips/{trip_id}/leave",
                "/api/v1/trips/{trip_id}/members",
                "/api/v1/me",
                "/api/v1/me/dump-id",
                "/api/v1/users/by-dump-id/{dump_id}",
                "/api/v1/friends",
                "/api/v1/friends/{user_id}",
                "/api/v1/friends/requests",
                "/api/v1/friends/requests/{request_id}",
                "/api/v1/friends/requests/{request_id}/accept",
                "/api/v1/friends/requests/{request_id}/decline",
                "/api/v1/trips/{trip_id}/photos",
            }


def test_database_url_requires_asyncpg_and_hides_invalid_input() -> None:
    with pytest.raises(ValidationError) as error:
        Settings(
            _env_file=None,
            database_url="sqlite:///private-value",
            redis_url="redis://localhost:6379/0",
        )
    assert "private-value" not in str(error.value)


def test_missing_configuration_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_env_file_is_anchored_to_backend_directory() -> None:
    """TASK-51: backend/.env is found whatever the working directory."""
    backend = Path(__file__).resolve().parents[1]
    assert Path(Settings.model_config["env_file"]) == backend / ".env"


def test_auth_settings_required_and_secret_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("APPLE_BUNDLE_ID", raising=False)
    monkeypatch.setenv("S3_BUCKET", "dump-test")
    monkeypatch.setenv("S3_ACCESS_KEY", "test-access")
    monkeypatch.setenv("S3_SECRET_KEY", "test-secret")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jwt_secret="short", apple_bundle_id="com.example.dump")
    ok = Settings(
        _env_file=None, jwt_secret="s" * 32, apple_bundle_id="com.example.dump"
    )
    assert "s" * 32 not in repr(ok)
    assert ok.jwt_secret.get_secret_value() == "s" * 32


def test_storage_settings_required_and_secrets_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TASK-6: no default bucket or keys; an empty endpoint means AWS itself."""
    for name in ("S3_BUCKET", "S3_ACCESS_KEY", "S3_SECRET_KEY", "S3_ENDPOINT_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError):
        StorageSettings(_env_file=None)
    ok = StorageSettings(
        _env_file=None,
        s3_endpoint_url="",
        s3_bucket="dump",
        s3_access_key="access-value",
        s3_secret_key="secret-value",
    )
    assert ok.s3_endpoint_url is None
    assert ok.s3_region == "us-east-1"
    assert "secret-value" not in repr(ok)
    assert "access-value" not in repr(ok)


def test_compose_passes_every_setting_to_app_containers() -> None:
    """.env is not copied into images, so each setting must be passed explicitly."""
    compose = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text()
    )
    required = {name.upper() for name in Settings.model_fields}
    for service in ("api", "worker", "beat"):
        assert required <= set(compose["services"][service]["environment"]), service


async def test_session_without_startup_explains_what_to_do() -> None:
    """TASK-67: a clear error, not AttributeError, if lifespan never ran."""
    app = create_app(settings())

    @app.get("/needs-db")
    async def needs_db(session: AsyncSession = Depends(get_session)) -> dict:  # noqa: B008
        return {}

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=True)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        with pytest.raises(RuntimeError, match="lifespan"):
            await client.get("/needs-db")
