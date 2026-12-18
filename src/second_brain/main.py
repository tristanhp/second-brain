"""FastAPI application factory.

Run with `uvicorn second_brain.main:app` or `uvicorn --factory second_brain.main:create_app`.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import date
from zoneinfo import ZoneInfo

from fastapi import FastAPI

from second_brain import __version__
from second_brain.api import ask, health, notes, search
from second_brain.api import auth as auth_api
from second_brain.api import tokens as tokens_api
from second_brain.auth.limiter import LoginLimiter
from second_brain.auth.sessions import SessionService
from second_brain.auth.tokens import TokenService
from second_brain.config import AppMode, Settings, get_settings
from second_brain.db.engine import create_engine, create_session_factory
from second_brain.mcp.server import mount as mount_mcp
from second_brain.mcp.server import running as running_mcp
from second_brain.providers.base import ChatModel, Embedder, ProviderError
from second_brain.providers.factory import build_chat, build_embedder
from second_brain.services.answering import AnswerService
from second_brain.services.jobs import Job, JobQueue, Outcome, Worker
from second_brain.services.notes import (
    InvalidNoteError,
    NoteNotFoundError,
    NoteService,
    VersionConflictError,
)
from second_brain.services.rerank import Reranker
from second_brain.services.retrieval import SearchService
from second_brain.services.titling import TitlingService


def create_app(
    settings: Settings | None = None,
    embedder: Embedder | None = None,
    chat: ChatModel | None = None,
    today: Callable[[], date] | None = None,
    *,
    run_worker: bool = True,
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
        chat_model = chat or build_chat(settings)
        queue = JobQueue(app.state.session_factory)
        app.state.sessions = SessionService(app.state.session_factory, settings)
        app.state.tokens = TokenService(app.state.session_factory)
        app.state.limiter = LoginLimiter(app.state.session_factory, settings)

        # Notes signal the worker and titling writes through notes, so the handler is
        # looked up when a job runs rather than when the worker is built.
        async def title(job: Job) -> Outcome:
            return await titling.run(job)

        worker = Worker(queue, title)
        app.state.jobs = queue
        app.state.worker = worker
        app.state.notes = NoteService(
            app.state.session_factory,
            provider,
            reranker.count_tokens,
            duplicate_window_minutes=settings.duplicate_window_minutes,
            timezone=timezone,
            on_job_queued=worker.signal,
        )
        titling = TitlingService(app.state.notes, chat_model, queue)
        app.state.titling = titling
        app.state.search = SearchService(
            app.state.session_factory, provider, reranker, timezone=timezone
        )
        app.state.answers = AnswerService(
            app.state.search,
            app.state.notes,
            chat_model,
            relevance_floor=settings.relevance_floor,
            timezone=timezone,
            today=today,
        )
        # The demo vault is loaded with its titles already generated.
        loop = (
            asyncio.create_task(worker.run())
            if run_worker and settings.app_mode is not AppMode.DEMO
            else None
        )
        try:
            async with running_mcp(mcp):
                yield
        finally:
            if loop:
                loop.cancel()
                with suppress(asyncio.CancelledError):
                    await loop
            await engine.dispose()

    app = FastAPI(title="Second Brain", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    mcp = mount_mcp(app)
    app.include_router(health.router)
    app.include_router(auth_api.router)
    app.include_router(tokens_api.router)
    app.include_router(notes.router)
    app.include_router(search.router)
    app.include_router(ask.router)
    for error in (NoteNotFoundError, InvalidNoteError, VersionConflictError, ProviderError):
        app.add_exception_handler(error, notes.handle_note_errors)
    return app


app = create_app()
