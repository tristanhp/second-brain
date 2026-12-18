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
    assert not {"notes", "note_versions", "chunks", "jobs", "api_tokens"} & _tables(database_url)

    command.upgrade(config, "head")
    assert "vector" in _extensions(database_url)
    assert {
        "notes",
        "note_versions",
        "chunks",
        "jobs",
        "api_tokens",
        "auth_state",
        "login_attempts",
        "oauth_clients",
        "oauth_grants",
        "oauth_codes",
        "oauth_tokens",
    } <= _tables(database_url)


def test_the_jobs_migration_queues_a_title_for_every_live_note(database_url: str) -> None:
    config = alembic_config(database_url)
    libpq = make_url(database_url).set(drivername="postgresql").render_as_string(False)
    insert = (
        "INSERT INTO notes (content, kind, source, content_hash, deleted_at) "
        "VALUES (%s, 'note', 'capture', %s, %s)"
    )
    command.downgrade(config, "0003")
    try:
        with psycopg.connect(libpq) as conn:
            conn.execute("TRUNCATE notes CASCADE")
            conn.execute(insert, ("live", "a", None))
            conn.execute(insert, ("deleted", "b", "2026-01-01"))
    finally:
        command.upgrade(config, "head")

    with psycopg.connect(libpq) as conn:
        queued = conn.execute(
            "SELECT n.content, j.status FROM jobs j JOIN notes n ON n.id = j.note_id"
        ).fetchall()
        conn.execute("TRUNCATE notes CASCADE")
    assert queued == [("live", "pending")]
