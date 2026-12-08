"""Environment-backed application configuration."""

from pathlib import Path

from pydantic import Field, PostgresDsn, RedisDsn, field_validator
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


class Settings(DatabaseSettings):
    """Require explicit database and broker addresses; never default credentials."""

    redis_url: RedisDsn = Field(repr=False)
