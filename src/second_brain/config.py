"""Application settings, read from the environment (and a local `.env` file in development)."""

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppMode(StrEnum):
    """Which deployment this process is: the owner's instance or the public demo."""

    PERSONAL = "personal"
    DEMO = "demo"


class EmbedderKind(StrEnum):
    """`fake` is for tests and offline development; it needs no key."""

    MISTRAL = "mistral"
    FAKE = "fake"


class ChatKind(StrEnum):
    """`fake` answers by quoting the top source; it is for tests and offline development."""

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
    chat: ChatKind = ChatKind.MISTRAL
    # Dated, not `-latest`, so answers and eval numbers only change with a commit.
    chat_model: str = "mistral-small-2603"
    model_timeout_seconds: float = Field(
        default=30, gt=0, description="How long to wait for one chat or embedding request."
    )
    relevance_floor: float = Field(
        default=5e-6,
        description="Below this top reranker score (0 to 1) a question is 'not found' "
        "without a chat call. Half the lowest top score of any answerable golden question "
        "(1.1e-5, measured with real embeddings), so it never blocks an answerable one.",
    )
    timezone: str = Field(
        default="Europe/Paris",
        description="The owner's time zone: date filters are whole days in it.",
    )
    models_dir: Path = Path("models")
    # The reranker is pinned by revision and checksum. `sb fetch-reranker` downloads it.
    reranker_repo: str = "cross-encoder/ms-marco-MiniLM-L6-v2"
    reranker_revision: str = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
    reranker_model_file: str = "onnx/model_quint8_avx2.onnx"
    reranker_model_sha256: str = "c80a8b34256ea453093d612e3ac48d3d965a0c0a48c7906709af8b8e28461bf9"
    reranker_tokenizer_sha256: str = (
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"
    )
    owner_password_hash: SecretStr | None = Field(
        default=None,
        description="Argon2 hash of the owner's password, from `sb set-password`. "
        "Without it nobody can log in.",
    )
    session_secret: SecretStr | None = Field(
        default=None,
        min_length=32,
        description="Signs session cookies. Without it nobody can log in.",
    )
    public_url: str = Field(
        default="http://localhost:8000",
        description="The address clients reach this app at, without a trailing slash. OAuth "
        "metadata and the consent page's links are built from it, so set it to the public "
        "https address when deployed.",
    )
    session_days: int = Field(default=30, ge=1, description="How long a session cookie lasts.")
    cookie_secure: bool = Field(
        default=True,
        description="Send the session cookie over HTTPS only. Turn off for plain-http "
        "development on a host the browser does not treat as secure.",
    )
    login_attempts_per_ip: int = Field(
        default=5, ge=1, description="Failed logins from one IP before 429."
    )
    login_attempts_total: int = Field(
        default=20, ge=1, description="Failed logins from anywhere before 429."
    )
    login_window_minutes: int = Field(
        default=15, ge=1, description="The sliding window both login limits count over."
    )
    duplicate_window_minutes: int = Field(
        default=5,
        description="A capture identical to a live note this recent returns that note.",
    )

    @field_validator("owner_password_hash", "session_secret", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """`.env.example` and compose pass an empty string for a secret that is not set."""
        return None if value == "" else value


@lru_cache
def get_settings() -> Settings:
    return Settings()
