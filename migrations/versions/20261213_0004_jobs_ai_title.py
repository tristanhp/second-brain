"""AI titles and the background job table.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE notes ADD COLUMN ai_title text")
    # A finished job is deleted, so the table holds only what is still to do or has failed.
    # One row per note and kind: queuing again resets that row.
    op.execute(
        """
        CREATE TABLE jobs (
            id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            kind       text NOT NULL CHECK (kind IN ('title')),
            note_id    uuid NOT NULL REFERENCES notes (id) ON DELETE CASCADE,
            status     text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'failed')),
            attempts   integer NOT NULL DEFAULT 0,
            run_after  timestamptz NOT NULL DEFAULT now(),
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (note_id, kind)
        )
        """
    )
    op.execute("CREATE INDEX jobs_due_idx ON jobs (run_after) WHERE status = 'pending'")
    # Notes captured before titling existed get a title like any other.
    op.execute(
        "INSERT INTO jobs (kind, note_id) "
        "SELECT 'title', id FROM notes WHERE deleted_at IS NULL ORDER BY created_at"
    )


def downgrade() -> None:
    op.execute("DROP TABLE jobs")
    op.execute("ALTER TABLE notes DROP COLUMN ai_title")
