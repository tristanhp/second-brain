"""Notes, their version history and their indexed chunks.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE notes (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            title        text,
            content      text NOT NULL,
            tags         text[] NOT NULL DEFAULT '{}',
            kind         text NOT NULL CHECK (kind IN ('thought', 'note', 'link')),
            source       text NOT NULL CHECK (source IN ('capture', 'import')),
            source_path  text,
            source_url   text,
            content_hash text NOT NULL,
            version      integer NOT NULL DEFAULT 1,
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now(),
            deleted_at   timestamptz
        )
        """
    )
    # One imported note per file, whether or not it was later deleted: the importer
    # relies on this to skip a file whose note was deleted in the app.
    op.execute("CREATE UNIQUE INDEX notes_source_path_key ON notes (source_path)")
    # Serves the duplicate-capture check: same hash, recent, still live.
    op.execute(
        "CREATE INDEX notes_content_hash_idx ON notes (content_hash, created_at) "
        "WHERE deleted_at IS NULL"
    )
    op.execute("CREATE INDEX notes_created_at_idx ON notes (created_at DESC)")

    op.execute(
        """
        CREATE TABLE note_versions (
            id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            note_id      uuid NOT NULL REFERENCES notes (id) ON DELETE CASCADE,
            version      integer NOT NULL,
            title        text,
            content      text NOT NULL,
            tags         text[] NOT NULL DEFAULT '{}',
            kind         text NOT NULL,
            source_url   text,
            content_hash text NOT NULL,
            author       text NOT NULL,
            created_at   timestamptz NOT NULL DEFAULT now(),
            UNIQUE (note_id, version)
        )
        """
    )

    # `text` is the raw chunk, used for display and quote checking. `tsv` is generated
    # so it cannot drift from the text: title weighs most, then heading path, then body.
    # The note title is copied onto each chunk for this; chunks are rewritten on every
    # note write, so the copy cannot go stale.
    op.execute(
        """
        CREATE TABLE chunks (
            id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            note_id         uuid NOT NULL REFERENCES notes (id) ON DELETE CASCADE,
            ordinal         integer NOT NULL,
            title           text NOT NULL DEFAULT '',
            heading_path    text NOT NULL DEFAULT '',
            text            text NOT NULL,
            tsv             tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', title), 'A')
                || setweight(to_tsvector('english', heading_path), 'B')
                || setweight(to_tsvector('english', text), 'C')
            ) STORED,
            embedding       vector(1024) NOT NULL,
            embedding_model text NOT NULL,
            UNIQUE (note_id, ordinal)
        )
        """
    )
    op.execute("CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv)")
    # No vector index yet: retrieval (step 4) decides between exact scan and HNSW once
    # there is something to measure.


def downgrade() -> None:
    op.execute("DROP TABLE chunks")
    op.execute("DROP TABLE note_versions")
    op.execute("DROP TABLE notes")
