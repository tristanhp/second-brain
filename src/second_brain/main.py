"""FastAPI application factory.

Run with `uvicorn second_brain.main:app` or `uvicorn --factory second_brain.main:create_app`.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
from zoneinfo import ZoneInfo

from fastapi import FastAPI

from second_brain import __version__
from second_brain.api import ask, health, notes, search
from second_brain.config import Settings, get_settings
from second_brain.db.engine import create_engine, create_session_factory
from second_brain.providers.base import ChatModel, Embedder, ProviderError
from second_brain.providers.factory import build_chat, build_embedder
from second_brain.services.answering import AnswerService
from second_brain.services.notes import (
    InvalidNoteError,
    NoteNotFoundError,
    NoteService,
    VersionConflictError,
)
from second_brain.services.rerank import Reranker
from second_brain.services.retrieval import SearchService


def create_app(
    settings: Settings | None = None,
    embedder: Embedder | None = None,
    chat: ChatModel | None = None,
    today: Callable[[], date] | None = None,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        reranker = await asyncio.to_thread(Reranker, settings)
        timezone = ZoneInfo(settings.timezone)
        engine = create_engine(settings.database_url)
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        provider = embedder or build_embedder(settings)
        app.state.notes = NoteService(
            app.state.session_factory,
            provider,
            reranker.count_tokens,
            duplicate_window_minutes=settings.duplicate_window_minutes,
            timezone=timezone,
        )
        app.state.search = SearchService(
            app.state.session_factory, provider, reranker, timezone=timezone
        )
        app.state.answers = AnswerService(
            app.state.search,
            app.state.notes,
            chat or build_chat(settings),
            relevance_floor=settings.relevance_floor,
            timezone=timezone,
            today=today,
        )
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="Second Brain", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.include_router(health.router)
    app.include_router(notes.router)
    app.include_router(search.router)
    app.include_router(ask.router)
    for error in (NoteNotFoundError, InvalidNoteError, VersionConflictError, ProviderError):
        app.add_exception_handler(error, notes.handle_note_errors)
    return app


app = create_app()
