"""FastAPI application factory.

Run with `uvicorn second_brain.main:app` or `uvicorn --factory second_brain.main:create_app`.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from second_brain import __version__
from second_brain.api import health, notes
from second_brain.config import Settings, get_settings
from second_brain.db.engine import create_engine, create_session_factory
from second_brain.providers.base import Embedder, ProviderError
from second_brain.providers.factory import build_embedder
from second_brain.services.notes import (
    InvalidNoteError,
    NoteNotFoundError,
    NoteService,
    VersionConflictError,
)


def create_app(settings: Settings | None = None, embedder: Embedder | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url)
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        app.state.notes = NoteService(
            app.state.session_factory,
            embedder or build_embedder(settings),
            duplicate_window_minutes=settings.duplicate_window_minutes,
        )
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="Second Brain", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.include_router(health.router)
    app.include_router(notes.router)
    for error in (NoteNotFoundError, InvalidNoteError, VersionConflictError, ProviderError):
        app.add_exception_handler(error, notes.handle_note_errors)
    return app


app = create_app()
