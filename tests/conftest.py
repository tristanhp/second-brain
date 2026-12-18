"""Shared fixtures.

Tests run against a real Postgres (design rule 3). Each test session creates its own
throwaway database on the server named by TEST_DATABASE_URL (default: the local
docker compose database), migrates it to head, and drops it afterwards.
"""

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import date

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.engine import make_url

from second_brain.config import Settings
from second_brain.main import create_app
from second_brain.providers.fake import FakeChat, FakeEmbedder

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
    name = f"second_brain_test_{uuid.uuid4().hex[:8]}"
    try:
        admin = psycopg.connect(_libpq(server_url), autocommit=True)
    except psycopg.OperationalError as exc:
        pytest.exit(
            f"Cannot reach Postgres at {make_url(server_url).render_as_string()}: {exc}\n"
            "Start it with `docker compose up -d db`, or set TEST_DATABASE_URL.",
            returncode=2,
        )
    with admin:
        admin.execute(f'CREATE DATABASE "{name}"')
        url = make_url(server_url).set(database=name).render_as_string(hide_password=False)
        try:
            command.upgrade(alembic_config(url), "head")
            yield url
        finally:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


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
        Settings(database_url=database_url),
        embedder=embedder,
        chat=chat,
        today=lambda: date(2026, 11, 20),
        # Tests drive the queue themselves with `app.state.worker.drain()`.
        run_worker=False,
    )
    async with application.router.lifespan_context(application):
        async with application.state.engine.begin() as conn:
            await conn.execute(text("TRUNCATE notes CASCADE"))
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c
