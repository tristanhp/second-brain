"""The demo vault indexed in a throwaway database, behind the app's own services."""

import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from second_brain.config import Settings
from second_brain.db.engine import create_engine, create_session_factory
from second_brain.db.models import Chunk, Note
from second_brain.evals.cache import CachedEmbedder, TitleCache
from second_brain.evals.golden import GoldenSet, load_golden
from second_brain.providers.base import ChatModel, Embedder
from second_brain.services.importer import import_folder
from second_brain.services.notes import NoteService
from second_brain.services.rerank import Reranker
from second_brain.services.retrieval import SearchService


@dataclass(frozen=True)
class Paths:
    """Where the evals' files live, from the repository root."""

    root: Path

    @property
    def golden(self) -> Path:
        return self.root / "evals" / "golden.yaml"

    @property
    def vault(self) -> Path:
        return self.root / "demo_vault"

    @property
    def embeddings(self) -> Path:
        return self.root / "evals" / "cache" / "embeddings.npz"

    @property
    def titles(self) -> Path:
        return self.root / "evals" / "cache" / "titles.json"

    @property
    def retrieval(self) -> Path:
        return self.root / "evals" / "results" / "retrieval.json"

    @property
    def live(self) -> Path:
        return self.root / "evals" / "results" / "live.json"

    @property
    def answers(self) -> Path:
        """The text of the last live run's answers, for reading. Not committed."""
        return self.root / "evals" / "live-answers.jsonl"

    @property
    def readme(self) -> Path:
        return self.root / "README.md"


@dataclass
class Workspace:
    golden: GoldenSet
    notes: NoteService
    search: SearchService
    timezone: ZoneInfo
    relevance_floor: float
    embedder: CachedEmbedder
    titles: TitleCache
    _engine: AsyncEngine
    _sessions: async_sessionmaker[AsyncSession]

    async def add_titles(self) -> None:
        """Give every note its AI title, through the same path as the titling job."""
        async with self._sessions() as session:
            notes = list(await session.scalars(select(Note).order_by(Note.source_path)))
        for note in notes:
            title = await self.titles.title(note.content, note.source_url)
            await self.notes.set_ai_title(note, title)
        await self.settle()

    async def settle(self) -> None:
        """Re-indexing leaves dead entries in the vector index, which take up places in a
        scan until they are vacuumed. On a live server autovacuum does it at some point;
        here it happens now, so that every run measures the same index."""
        async with self._engine.connect() as connection:
            autocommit = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await autocommit.execute(text("VACUUM ANALYZE chunks"))

    async def index_digest(self) -> str:
        """Identifies everything about the notes that retrieval and the prompts can see."""
        async with self._sessions() as session:
            rows = await session.execute(
                select(Note, Chunk)
                .join(Chunk, Chunk.note_id == Note.id)
                .order_by(Note.source_path, Chunk.ordinal)
            )
            seen = [
                [
                    note.source_path,
                    note.title,
                    int(note.created_at.timestamp()),
                    int(note.updated_at.timestamp()),
                    list(note.tags),
                    chunk.title,
                    chunk.heading_path,
                    chunk.text,
                    chunk.embedding_model,
                ]
                for note, chunk in rows
            ]
        return hashlib.sha256(json.dumps(seen, ensure_ascii=False).encode()).hexdigest()


@asynccontextmanager
async def open_workspace(
    settings: Settings,
    database_url: str,
    paths: Paths,
    *,
    embedder: Embedder | None = None,
    chat: ChatModel | None = None,
) -> AsyncIterator[Workspace]:
    """Import the demo vault, without titles. With no providers it runs from the caches alone."""
    golden = load_golden(paths.golden)
    timezone = ZoneInfo(golden.timezone)
    cached = CachedEmbedder(paths.embeddings, settings.embedding_model, embedder)
    reranker = Reranker(settings)
    engine = create_engine(database_url)
    sessions = create_session_factory(engine)
    try:
        notes = NoteService(sessions, cached, reranker.count_tokens, timezone=timezone)
        summary = await import_folder(notes, paths.vault)
        if summary.failures:
            raise RuntimeError(f"demo notes failed to import: {summary.failures}")
        workspace = Workspace(
            golden=golden,
            notes=notes,
            search=SearchService(sessions, cached, reranker, timezone=timezone),
            timezone=timezone,
            relevance_floor=settings.relevance_floor,
            embedder=cached,
            titles=TitleCache(paths.titles, settings.chat_model, chat),
            _engine=engine,
            _sessions=sessions,
        )
        await workspace.settle()
        yield workspace
    finally:
        await engine.dispose()
