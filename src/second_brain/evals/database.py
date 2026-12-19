"""A database of the evals' own, so a run can never touch the one the app is configured for."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url


@contextmanager
def throwaway_database(server_url: str, prefix: str) -> Iterator[str]:
    """Create a database next to the one in `server_url`, migrate it, and drop it after.

    Synchronous, and Alembic starts its own event loop: call it outside of one.
    """
    url = make_url(server_url)
    name = f"{prefix}_{uuid.uuid4().hex[:8]}"
    admin_url = url.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"'.encode())
        try:
            created = url.set(database=name).render_as_string(hide_password=False)
            config = Config("alembic.ini")
            config.attributes["database_url"] = created
            command.upgrade(config, "head")
            yield created
        finally:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'.encode())
