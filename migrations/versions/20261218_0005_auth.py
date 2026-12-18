"""API tokens, the session epoch and failed login attempts.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE api_tokens (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name         text NOT NULL CHECK (length(name) BETWEEN 1 AND 64),
            prefix       text NOT NULL,
            token_hash   text NOT NULL UNIQUE,
            scopes       text[] NOT NULL
                         CHECK (scopes <@ ARRAY['notes:read', 'notes:write'] AND scopes <> '{}'),
            created_at   timestamptz NOT NULL DEFAULT now(),
            expires_at   timestamptz,
            last_used_at timestamptz,
            revoked_at   timestamptz
        )
        """
    )
    # Names are what the author field and the CLI show, so they must be unambiguous. A
    # revoked token gives its name back.
    op.execute(
        "CREATE UNIQUE INDEX api_tokens_name_idx ON api_tokens (name) WHERE revoked_at IS NULL"
    )
    # One row. Bumping the epoch invalidates every session cookie issued before.
    op.execute(
        """
        CREATE TABLE auth_state (
            id            smallint PRIMARY KEY CHECK (id = 1),
            session_epoch integer NOT NULL DEFAULT 1
        )
        """
    )
    op.execute("INSERT INTO auth_state (id) VALUES (1)")
    op.execute(
        """
        CREATE TABLE login_attempts (
            id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            ip           text NOT NULL,
            attempted_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX login_attempts_at_idx ON login_attempts (attempted_at)")


def downgrade() -> None:
    op.execute("DROP TABLE login_attempts")
    op.execute("DROP TABLE auth_state")
    op.execute("DROP TABLE api_tokens")
