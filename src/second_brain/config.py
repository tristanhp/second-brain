"""Application settings, read from the environment (and a local `.env` file in development)."""

from enum import StrEnum
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppMode(StrEnum):
    """Which deployment this process is: the owner's instance or the public demo."""

    PERSONAL = "personal"
    DEMO = "demo"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = Field(
        default="postgresql+psycopg://second_brain:second_brain@localhost:5432/second_brain",
        description="SQLAlchemy URL. Must use the async-capable psycopg 3 driver.",
    )
    app_mode: AppMode = AppMode.PERSONAL
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
