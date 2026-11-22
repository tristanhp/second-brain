"""Application settings, read from the environment (and a local `.env` file in development)."""

from enum import StrEnum
from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppMode(StrEnum):
    """Which deployment this process is: the owner's instance or the public demo."""

    PERSONAL = "personal"
    DEMO = "demo"


class EmbedderKind(StrEnum):
    """`fake` is for tests and offline development; it needs no key."""

    MISTRAL = "mistral"
    FAKE = "fake"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = Field(
        default="postgresql+psycopg://second_brain:second_brain@localhost:5432/second_brain",
        description="SQLAlchemy URL. Must use the async-capable psycopg 3 driver.",
    )
    app_mode: AppMode = AppMode.PERSONAL
    log_level: str = "INFO"

    embedder: EmbedderKind = EmbedderKind.MISTRAL
    mistral_api_key: SecretStr | None = None
    embedding_model: str = "mistral-embed"
    duplicate_window_minutes: int = Field(
        default=5,
        description="A capture identical to a live note this recent returns that note.",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
