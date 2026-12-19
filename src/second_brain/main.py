"""FastAPI application factory.

Run with `uvicorn second_brain.main:app` or `uvicorn --factory second_brain.main:create_app`.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import date
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from pydantic import AnyHttpUrl

from second_brain import __version__
from second_brain.api import ask, health, notes, search
from second_brain.api import auth as auth_api
from second_brain.api import oauth as oauth_api
from second_brain.api import tokens as tokens_api
from second_brain.auth.limiter import LoginLimiter
from second_brain.auth.oauth import OAuthService
from second_brain.auth.sessions import SessionService
from second_brain.auth.tokens import READ, WRITE, TokenService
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
from second_brain.web import mount as mount_web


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
        app.state.oauth = OAuthService(app.state.session_factory, settings)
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
    _mount_oauth(app, settings)
    app.include_router(health.router)
    app.include_router(auth_api.router)
    app.include_router(tokens_api.router)
    app.include_router(oauth_api.router)
    app.include_router(notes.router)
    app.include_router(search.router)
    app.include_router(ask.router)
    mount_web(app)
    for error in (NoteNotFoundError, InvalidNoteError, VersionConflictError, ProviderError):
        app.add_exception_handler(error, notes.handle_note_errors)
    return app


class _LateProvider:
    """The SDK's OAuth routes are built with the app, but the service behind them needs the
    database, which the lifespan opens. Every call is passed to the service when it is made."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def __getattr__(self, name: str) -> object:
        return getattr(self._app.state.oauth, name)


def _mount_oauth(app: FastAPI, settings: Settings) -> None:
    """The protocol endpoints the MCP SDK provides: `/authorize`, `/token`, `/register`,
    `/revoke` and the two `/.well-known` documents. They are public by nature: each one
    authenticates its caller itself (a client secret, a code, or the owner's consent)."""
    base = settings.public_url
    app.router.routes.extend(
        create_auth_routes(
            _LateProvider(app),  # type: ignore[arg-type]
            issuer_url=AnyHttpUrl(base),
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[READ, WRITE], default_scopes=[READ, WRITE]
            ),
            revocation_options=RevocationOptions(enabled=True),
        )
    )
    app.router.routes.extend(
        create_protected_resource_routes(
            resource_url=AnyHttpUrl(f"{base}/mcp"),
            authorization_servers=[AnyHttpUrl(base)],
            scopes_supported=[READ, WRITE],
        )
    )


app = create_app()
