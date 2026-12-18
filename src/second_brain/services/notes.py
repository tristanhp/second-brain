"""Capture, edit, delete, restore and version history.

Every write follows the same path (docs/architecture.md, "Capture and indexing"):
normalise and hash, chunk, embed in one batched call, and only then open a transaction
that writes the note, appends the version and replaces the chunks. No transaction is held
across the network call, and a provider failure stores nothing.

The same transaction queues a titling job when the content or URL is new. The job's result
comes back through `set_ai_title`, which re-indexes the note under the new title.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from second_brain.db.models import Chunk, Note, NoteVersion
from second_brain.providers.base import Embedder
from second_brain.services.chunking import TokenCounter, chunk_markdown, embedding_text
from second_brain.services.filters import OR_TSQUERY, note_filters
from second_brain.services.jobs import discard_jobs, enqueue_title
from second_brain.services.query_plan import QueryPlan

THOUGHT_MAX_CHARS = 280
TITLE_MAX_CHARS = 80
KINDS = ("thought", "note", "link")
# Another writer can get in while an edit is being embedded; each try starts from fresh.
_REWRITE_TRIES = 3

_URL = re.compile(r"^https?://\S+$")
_HEADING_LINE = re.compile(r"^#{1,6}\s", re.MULTILINE)


class NoteError(Exception):
    """Base class for errors the API turns into a response."""


class InvalidNoteError(NoteError):
    pass


class NoteNotFoundError(NoteError):
    pass


class VersionConflictError(NoteError):
    """An edit was based on a version that is no longer the latest."""

    def __init__(self, current: Note) -> None:
        super().__init__(f"note is at version {current.version}")
        self.current = current


@dataclass(frozen=True)
class NoteDraft:
    """What a caller supplies. Everything but `content` is optional."""

    content: str
    title: str | None = None
    tags: list[str] | None = None
    kind: str | None = None
    url: str | None = None


@dataclass(frozen=True)
class Fields:
    """A draft after normalisation: exactly what a version records."""

    title: str | None
    content: str
    tags: list[str]
    kind: str
    source_url: str | None

    @property
    def content_hash(self) -> str:
        payload = [self.title, self.content, sorted(self.tags), self.kind, self.source_url]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()


class ImportStatus(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
    SKIPPED_DELETED = "skipped_deleted"


def normalise(draft: NoteDraft) -> Fields:
    content = draft.content.strip()
    if not content:
        raise InvalidNoteError("content is empty")
    if draft.kind is not None and draft.kind not in KINDS:
        raise InvalidNoteError(f"kind must be one of {', '.join(KINDS)}")

    url = (draft.url or "").strip() or None
    if url is not None and not _URL.match(url):
        raise InvalidNoteError("url must start with http:// or https://")
    kind = draft.kind
    if url is None and kind in (None, "link"):
        # A capture that opens with a URL is a link; the rest is the owner's comment.
        first, _, rest = content.partition("\n")
        head, _, tail = first.strip().partition(" ")
        if _URL.match(head):
            url = head
            content = "\n".join(part for part in (tail.strip(), rest.strip()) if part) or head
            kind = kind or "link"
    if kind is None:
        if url is not None:
            kind = "link"
        elif len(content) < THOUGHT_MAX_CHARS and not _HEADING_LINE.search(content):
            kind = "thought"
        else:
            kind = "note"
    if kind == "link" and url is None:
        raise InvalidNoteError("a link needs a url")

    tags = list(dict.fromkeys(t.strip().lower() for t in draft.tags or [] if t.strip()))
    title = (draft.title or "").strip() or None
    return Fields(title=title, content=content, tags=tags, kind=kind, source_url=url)


def index_title(fields: Fields, ai_title: str | None = None) -> str:
    """The title chunks are indexed under: the human and AI titles together, and the note's
    first line while it has neither."""
    if ai_title:
        if fields.title and fields.title.casefold() != ai_title.casefold():
            return f"{fields.title} | {ai_title}"
        return ai_title
    if fields.title:
        return fields.title
    first_line = next((line for line in fields.content.splitlines() if line.strip()), "")
    first_line = first_line.lstrip("#").strip()
    return first_line[:TITLE_MAX_CHARS]


class NoteService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        embedder: Embedder,
        count_tokens: TokenCounter,
        *,
        duplicate_window_minutes: int = 5,
        timezone: ZoneInfo | None = None,
        on_job_queued: Callable[[], None] = lambda: None,
    ) -> None:
        self._sessions = session_factory
        self._embedder = embedder
        self._window = duplicate_window_minutes
        self._count_tokens = count_tokens
        self._timezone = timezone or ZoneInfo("UTC")
        self._on_job_queued = on_job_queued

    # --- reads -----------------------------------------------------------------------

    async def get(self, note_id: uuid.UUID) -> Note:
        async with self._sessions() as session:
            return await _live_note(session, note_id)

    async def list_notes(
        self, plan: QueryPlan, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Note], int]:
        """Every note matching the plan, newest first, one page at a time, with the total.

        This is a database query, not a ranking: search text, when present, is only a
        full-text condition.
        """
        conditions, params = note_filters(plan, self._timezone)
        if plan.search_text:
            conditions += (
                " AND EXISTS (SELECT 1 FROM chunks WHERE chunks.note_id = notes.id"  # noqa: S608
                f" AND chunks.tsv @@ {OR_TSQUERY})"
            )
            params["search_text"] = plan.search_text
        where = text(conditions).bindparams(**params)
        async with self._sessions() as session:
            total = await session.scalar(select(func.count()).select_from(Note).where(where))
            result = await session.scalars(
                select(Note)
                .where(where)
                .order_by(Note.created_at.desc(), Note.id.desc())
                .limit(limit)
                .offset(offset)
            )
            return list(result), total or 0

    async def versions(self, note_id: uuid.UUID) -> list[NoteVersion]:
        async with self._sessions() as session:
            await _live_note(session, note_id)
            result = await session.scalars(
                select(NoteVersion)
                .where(NoteVersion.note_id == note_id)
                .order_by(NoteVersion.version.desc())
            )
            return list(result)

    # --- writes ----------------------------------------------------------------------

    async def capture(self, draft: NoteDraft, *, author: str) -> tuple[Note, bool]:
        """Create a note. Returns the note and whether it is new.

        A capture identical to a live note from the last few minutes returns that note,
        so a double tap or a client retry does not create a twin.
        """
        fields = normalise(draft)
        async with self._sessions() as session:
            existing = await session.scalar(
                select(Note)
                .where(
                    Note.content_hash == fields.content_hash,
                    Note.deleted_at.is_(None),
                    Note.created_at > func.now() - timedelta(minutes=self._window),
                )
                .order_by(Note.created_at.desc())
                .limit(1)
            )
        if existing is not None:
            return existing, False
        chunks = await self._embed(fields)
        async with self._sessions.begin() as session:
            note = Note(source="capture", version=0, **_columns(fields))
            session.add(note)
            await session.flush()
            await _append_version(session, note, fields, author)
            _replace_chunks(session, note, chunks)
            await enqueue_title(session, note.id)
        self._on_job_queued()
        return note, True

    async def update(
        self, note_id: uuid.UUID, draft: NoteDraft, *, base_version: int, author: str
    ) -> Note:
        """Edit a note. Refused with `VersionConflictError` if it moved on since `base_version`."""
        fields = normalise(draft)
        return await self._rewrite(note_id, fields, author=author, base_version=base_version)

    async def restore(self, note_id: uuid.UUID, version: int, *, author: str) -> Note:
        """Bring an old version back as a new one, so history stays append-only."""
        async with self._sessions() as session:
            await _live_note(session, note_id)
            old = await session.scalar(
                select(NoteVersion).where(
                    NoteVersion.note_id == note_id, NoteVersion.version == version
                )
            )
        if old is None:
            raise NoteNotFoundError(f"note {note_id} has no version {version}")
        fields = Fields(old.title, old.content, list(old.tags), old.kind, old.source_url)
        return await self._rewrite(note_id, fields, author=author, base_version=None)

    async def delete(self, note_id: uuid.UUID) -> None:
        """Soft-delete: the note and its history stay, its chunks go."""
        async with self._sessions.begin() as session:
            note = await _live_note(session, note_id, lock=True)
            note.deleted_at = datetime.now(UTC)
            await session.execute(delete(Chunk).where(Chunk.note_id == note_id))
            await discard_jobs(session, note_id)

    async def set_ai_title(self, read: Note, ai_title: str) -> bool:
        """Store the title generated from `read` and re-index the note under it, finishing
        its job. Returns False, storing nothing, if the note has moved on since.

        Derived data: no version is added and `updated_at` does not move.
        """
        unchanged = read.ai_title == ai_title
        chunks = [] if unchanged else await self._embed(_fields(read), ai_title)
        async with self._sessions.begin() as session:
            note = await session.scalar(select(Note).where(Note.id == read.id).with_for_update())
            if note is None or note.deleted_at is not None:
                await discard_jobs(session, read.id)
                return True
            if note.version != read.version or (unchanged and note.ai_title != ai_title):
                return False
            if not unchanged:
                note.ai_title = ai_title
                await session.execute(delete(Chunk).where(Chunk.note_id == note.id))
                _replace_chunks(session, note, chunks)
            await discard_jobs(session, note.id)
        return True

    async def import_note(
        self,
        source_path: str,
        draft: NoteDraft,
        *,
        created_at: datetime,
        updated_at: datetime | None,
    ) -> ImportStatus:
        """Create or update the note for a file. Keyed by path, so re-import adds versions."""
        fields = normalise(draft)
        async with self._sessions() as session:
            existing = await session.scalar(select(Note).where(Note.source_path == source_path))
        if existing is None:
            chunks = await self._embed(fields)
            async with self._sessions.begin() as session:
                note = Note(
                    source="import",
                    source_path=source_path,
                    version=0,
                    **_columns(fields),
                )
                note.created_at = created_at
                note.updated_at = updated_at or created_at
                session.add(note)
                await session.flush()
                await _append_version(session, note, fields, "import")
                _replace_chunks(session, note, chunks)
                await enqueue_title(session, note.id)
            self._on_job_queued()
            return ImportStatus.CREATED
        if existing.deleted_at is not None:
            return ImportStatus.SKIPPED_DELETED
        if existing.content_hash == fields.content_hash:
            return ImportStatus.UNCHANGED
        await self._rewrite(
            existing.id, fields, author="import", base_version=None, updated_at=updated_at
        )
        return ImportStatus.UPDATED

    # --- internals -------------------------------------------------------------------

    async def _embed(self, fields: Fields, ai_title: str | None = None) -> list[Chunk]:
        title = index_title(fields, ai_title)
        pieces = chunk_markdown(fields.content, self._count_tokens, title=title)
        vectors = await self._embedder.embed_documents(
            [embedding_text(title, piece) for piece in pieces]
        )
        return [
            Chunk(
                ordinal=ordinal,
                title=title,
                heading_path=piece.heading_path,
                text=piece.text,
                embedding=vector,
                embedding_model=self._embedder.model,
            )
            for ordinal, (piece, vector) in enumerate(zip(pieces, vectors, strict=True))
        ]

    async def _rewrite(
        self,
        note_id: uuid.UUID,
        fields: Fields,
        *,
        author: str,
        base_version: int | None,
        updated_at: datetime | None = None,
    ) -> Note:
        for _ in range(_REWRITE_TRIES):
            async with self._sessions() as session:
                current = await _live_note(session, note_id)
            if base_version is not None and current.version != base_version:
                raise VersionConflictError(current)
            if current.content_hash == fields.content_hash:
                return current
            # The old AI title stays in the index until the new job replaces it.
            chunks = await self._embed(fields, current.ai_title)
            retitle = (fields.content, fields.source_url) != (current.content, current.source_url)
            async with self._sessions.begin() as session:
                note = await _live_note(session, note_id, lock=True)
                # Re-check under the row lock: another writer may have got in meanwhile.
                expected = base_version if base_version is not None else current.version
                if note.version != expected:
                    raise VersionConflictError(note)
                if note.ai_title != current.ai_title:
                    continue  # titled while we embedded: embed again under the new title
                for column, value in _columns(fields).items():
                    setattr(note, column, value)
                note.updated_at = updated_at or datetime.now(UTC)
                await _append_version(session, note, fields, author)
                await session.execute(delete(Chunk).where(Chunk.note_id == note_id))
                _replace_chunks(session, note, chunks)
                if retitle:
                    await enqueue_title(session, note_id)
            if retitle:
                self._on_job_queued()
            return note
        raise VersionConflictError(current)


def _fields(note: Note) -> Fields:
    return Fields(note.title, note.content, list(note.tags), note.kind, note.source_url)


def _columns(fields: Fields) -> dict[str, object]:
    return {
        "title": fields.title,
        "content": fields.content,
        "tags": fields.tags,
        "kind": fields.kind,
        "source_url": fields.source_url,
        "content_hash": fields.content_hash,
    }


async def _live_note(session: AsyncSession, note_id: uuid.UUID, *, lock: bool = False) -> Note:
    query = select(Note).where(Note.id == note_id, Note.deleted_at.is_(None))
    note = await session.scalar(query.with_for_update() if lock else query)
    if note is None:
        raise NoteNotFoundError(f"note {note_id} not found")
    return note


async def _append_version(session: AsyncSession, note: Note, fields: Fields, author: str) -> None:
    note.version += 1
    session.add(
        NoteVersion(
            note_id=note.id,
            version=note.version,
            title=fields.title,
            content=fields.content,
            tags=fields.tags,
            kind=fields.kind,
            source_url=fields.source_url,
            content_hash=fields.content_hash,
            author=author,
        )
    )
    await session.flush()


def _replace_chunks(session: AsyncSession, note: Note, chunks: list[Chunk]) -> None:
    for chunk in chunks:
        chunk.note_id = note.id
        session.add(chunk)
