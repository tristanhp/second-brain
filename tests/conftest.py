"""Shared fixtures.

Tests run against a real Postgres (design rule 3). Each test session creates its own
throwaway database on the server named by TEST_DATABASE_URL (default: the local
docker compose database), migrates it to head, and drops it afterwards.
"""

import os
from collections.abc import AsyncIterator, Iterator
from datetime import date

import httpx
import psycopg
import pytest
from alembic.config import Config
from argon2 import PasswordHasher
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.engine import make_url

from second_brain.auth.sessions import COOKIE_NAME
from second_brain.config import Settings
from second_brain.evals.database import throwaway_database
from second_brain.main import create_app
from second_brain.providers.fake import FakeChat, FakeEmbedder

PASSWORD = "correct horse battery staple"  # noqa: S105
# Cheap argon2 parameters: verification reads them from the hash, so login still works.
PASSWORD_HASH = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
SESSION_SECRET = "x" * 48
ORIGIN = "http://test"

# Settings for tests that build their own app, so they can sign in.
AUTH: dict[str, object] = {
    "owner_password_hash": PASSWORD_HASH,
    "session_secret": SESSION_SECRET,
    "cookie_secure": False,
}


async def sign_in(app: FastAPI, client: httpx.AsyncClient) -> httpx.AsyncClient:
    """Gives `client` the owner's session cookie, as a login would."""
    client.cookies.set(COOKIE_NAME, await app.state.sessions.issue())
    client.headers["Origin"] = str(client.base_url).rstrip("/")
    return client


DEFAULT_URL = "postgresql+psycopg://second_brain:second_brain@localhost:5432/second_brain"


def alembic_config(database_url: str) -> Config:
    config = Config("alembic.ini")
    config.attributes["database_url"] = database_url
    return config


def _libpq(url: str) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    server_url = os.environ.get("TEST_DATABASE_URL", DEFAULT_URL)
    try:
        psycopg.connect(_libpq(server_url)).close()
    except psycopg.OperationalError as exc:
        pytest.exit(
            f"Cannot reach Postgres at {make_url(server_url).render_as_string()}: {exc}\n"
            "Start it with `docker compose up -d db`, or set TEST_DATABASE_URL.",
            returncode=2,
        )
    with throwaway_database(server_url, "second_brain_test") as url:
        yield url


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def chat() -> FakeChat:
    return FakeChat()


@pytest.fixture
async def app(database_url: str, embedder: FakeEmbedder, chat: FakeChat) -> AsyncIterator[FastAPI]:
    """The app on a clean database, with the deterministic fakes and "today" fixed at the
    demo vault's date."""
    application = create_app(
        Settings(database_url=database_url, **AUTH),  # type: ignore[arg-type]
        embedder=embedder,
        chat=chat,
        today=lambda: date(2026, 11, 20),
        # Tests drive the queue themselves with `app.state.worker.drain()`.
        run_worker=False,
    )
    async with application.router.lifespan_context(application):
        async with application.state.engine.begin() as conn:
            await conn.execute(text("TRUNCATE notes CASCADE"))
            await conn.execute(text("TRUNCATE api_tokens, login_attempts, oauth_clients CASCADE"))
            await conn.execute(text("UPDATE auth_state SET session_epoch = 1"))
        yield application


@pytest.fixture
async def anonymous(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """A browser or script that has not authenticated."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers={"Origin": ORIGIN}
    ) as c:
        yield c


@pytest.fixture
async def client(app: FastAPI, anonymous: httpx.AsyncClient) -> httpx.AsyncClient:
    """The owner, logged in with a session cookie."""
    return await sign_in(app, anonymous)
