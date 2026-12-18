"""OAuth for MCP clients: registered clients, consented grants, codes and tokens.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Dynamic registration is open, so a client row proves nothing until a grant exists for it.
    op.execute(
        """
        CREATE TABLE oauth_clients (
            client_id  text PRIMARY KEY,
            info       jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # One grant is one consent by the owner. Revoking it cuts off every token it issued.
    op.execute(
        """
        CREATE TABLE oauth_grants (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            client_id    text NOT NULL REFERENCES oauth_clients ON DELETE CASCADE,
            scopes       text[] NOT NULL
                         CHECK (scopes <@ ARRAY['notes:read', 'notes:write'] AND scopes <> '{}'),
            resource     text,
            created_at   timestamptz NOT NULL DEFAULT now(),
            last_used_at timestamptz,
            revoked_at   timestamptz
        )
        """
    )
    op.execute("CREATE INDEX oauth_grants_client_idx ON oauth_grants (client_id)")
    # Authorization codes are single use: exchanging one deletes it. Only the hash is kept.
    op.execute(
        """
        CREATE TABLE oauth_codes (
            code_hash                    text PRIMARY KEY,
            grant_id                     uuid NOT NULL REFERENCES oauth_grants ON DELETE CASCADE,
            code_challenge               text NOT NULL,
            redirect_uri                 text NOT NULL,
            redirect_uri_provided_explicitly boolean NOT NULL,
            expires_at                   timestamptz NOT NULL
        )
        """
    )
    # Access and refresh tokens, hashed. A refresh token is spent when it is exchanged; the
    # row stays so that presenting it again is recognised as reuse.
    op.execute(
        """
        CREATE TABLE oauth_tokens (
            token_hash text PRIMARY KEY,
            grant_id   uuid NOT NULL REFERENCES oauth_grants ON DELETE CASCADE,
            kind       text NOT NULL CHECK (kind IN ('access', 'refresh')),
            expires_at timestamptz NOT NULL,
            spent_at   timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX oauth_tokens_grant_idx ON oauth_tokens (grant_id)")


def downgrade() -> None:
    op.execute("DROP TABLE oauth_tokens")
    op.execute("DROP TABLE oauth_codes")
    op.execute("DROP TABLE oauth_grants")
    op.execute("DROP TABLE oauth_clients")
