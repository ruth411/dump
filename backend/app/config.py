"""Environment-backed application configuration."""

from pathlib import Path

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/.env, wherever commands are run from.
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class DatabaseSettings(BaseSettings):
    """Database address only, for tools such as Alembic that need nothing else."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    database_url: PostgresDsn = Field(repr=False)

    @field_validator("database_url")
    @classmethod
    def require_asyncpg(cls, value: PostgresDsn) -> PostgresDsn:
        """Keep the API and migration driver consistent."""
        if value.scheme != "postgresql+asyncpg":
            raise ValueError("DATABASE_URL must use postgresql+asyncpg")
        return value


class BrokerSettings(BaseSettings):
    """Redis address only, for the Celery worker to start (TASK-66)."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    redis_url: RedisDsn = Field(repr=False)


class StorageSettings(BaseSettings):
    """Photo storage: S3, or MinIO locally (TASK-6). Jobs read only this."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    # Unset for AWS; MinIO's address locally (http://minio:9000 in compose).
    s3_endpoint_url: str | None = None
    s3_region: str = "us-east-1"
    s3_bucket: str = Field(min_length=1)
    s3_access_key: SecretStr = Field(min_length=1)
    s3_secret_key: SecretStr = Field(min_length=1)

    @field_validator("s3_endpoint_url")
    @classmethod
    def empty_means_aws(cls, value: str | None) -> str | None:
        """Compose passes an unset variable as ""; that means no endpoint."""
        return value or None


class Settings(DatabaseSettings, BrokerSettings, StorageSettings):
    """Require explicit database and broker addresses; never default credentials."""

    # Signs access tokens; generate with secrets.token_urlsafe(48).
    jwt_secret: SecretStr = Field(min_length=32)
    # The iOS app's bundle ID: the audience of Apple identity tokens.
    apple_bundle_id: str = Field(min_length=1)
