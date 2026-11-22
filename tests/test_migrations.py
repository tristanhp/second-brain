import psycopg
from alembic import command
from sqlalchemy.engine import make_url

from tests.conftest import alembic_config


def _extensions(url: str) -> set[str]:
    libpq = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(libpq) as conn:
        return {row[0] for row in conn.execute("SELECT extname FROM pg_extension")}


def _tables(url: str) -> set[str]:
    libpq = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(libpq) as conn:
        rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        return {row[0] for row in rows}


def test_head_enables_pgvector(database_url: str) -> None:
    assert "vector" in _extensions(database_url)


def test_migrations_round_trip(database_url: str) -> None:
    config = alembic_config(database_url)

    command.downgrade(config, "base")
    assert "vector" not in _extensions(database_url)
    assert not {"notes", "note_versions", "chunks"} & _tables(database_url)

    command.upgrade(config, "head")
    assert "vector" in _extensions(database_url)
    assert {"notes", "note_versions", "chunks"} <= _tables(database_url)
