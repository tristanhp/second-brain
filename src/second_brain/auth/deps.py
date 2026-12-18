"""The single place that decides who may call a route (design rule 6).

`authenticate` accepts a bearer API token or a session cookie. Routers depend on
`require_scope(...)`, which adds the scope check; `tests/test_auth.py` calls every route
anonymously, so a router added without a guard fails there. OAuth access tokens are a third
kind of bearer, accepted on `/mcp` only: a connector gets the MCP tools and nothing wider.
"""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, Response

from second_brain.auth.oauth import ACCESS_PREFIX, OAuthService
from second_brain.auth.sessions import COOKIE_NAME, RENEW_AFTER_SECONDS, SessionService
from second_brain.auth.tokens import READ, SCOPES, WRITE, TokenService

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True)
class Principal:
    """Who is calling. `author` is what a write records in the version history."""

    author: str
    scopes: frozenset[str]
    via: Literal["session", "token", "oauth"]


def _unauthorized(detail: str = "Authentication required") -> HTTPException:
    return HTTPException(401, detail, headers={"WWW-Authenticate": "Bearer"})


def check_origin(request: Request, *, required: bool) -> None:
    """CSRF defence for cookie requests: the Origin header must be this app's own host.

    Browsers send it on every cross-site write, and a page on another site cannot forge
    it. Bearer requests skip this, since a browser never attaches those by itself.
    """
    origin = request.headers.get("origin")
    if origin is None:
        if required:
            raise HTTPException(403, "Origin header required")
        return
    if urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Cross-origin request refused")


async def bearer_principal(
    tokens: TokenService, oauth: OAuthService, header: str, *, mcp: bool
) -> Principal:
    """Who an `Authorization` header names. Shared by the REST routes and `/mcp`, so one
    function decides what a bearer credential is worth. `mcp` says whether the request is for
    `/mcp`, the only place an OAuth access token is accepted."""
    scheme, _, value = header.partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value:
        raise _unauthorized("Use an Authorization: Bearer token")
    if value.startswith(ACCESS_PREFIX):
        if not mcp:
            raise _unauthorized("OAuth access tokens work on /mcp only")
        caller = await oauth.authenticate(value)
        if caller is None:
            raise _unauthorized("Invalid, expired or revoked token")
        return Principal(f"oauth:{caller.client_name}", caller.scopes, "oauth")
    token = await tokens.authenticate(value)
    if token is None:
        raise _unauthorized("Invalid, expired or revoked token")
    return Principal(f"token:{token.name}", frozenset(token.scopes), "token")


async def authenticate(request: Request, response: Response) -> Principal:
    header = request.headers.get("authorization")
    if header is not None:
        return await bearer_principal(
            request.app.state.tokens, request.app.state.oauth, header, mcp=False
        )

    cookie = request.cookies.get(COOKIE_NAME)
    if cookie is None:
        raise _unauthorized()
    sessions: SessionService = request.app.state.sessions
    info = await sessions.verify(cookie)
    if info is None:
        raise _unauthorized("Session expired")
    if request.method not in SAFE_METHODS:
        check_origin(request, required=True)
    if info.age_seconds > RENEW_AFTER_SECONDS:
        sessions.set_cookie(response, await sessions.issue())
    return Principal("owner", SCOPES, "session")


Caller = Annotated[Principal, Depends(authenticate)]


def require_scope(scope: str) -> Callable[..., Coroutine[Any, Any, Principal]]:
    async def check(principal: Caller) -> Principal:
        if scope not in principal.scopes:
            raise HTTPException(403, f"This credential lacks the {scope} scope")
        return principal

    return check


async def require_session(principal: Caller) -> Principal:
    """For what a token must not do, such as creating tokens."""
    if principal.via != "session":
        raise HTTPException(403, "This needs the owner's login session, not a token")
    return principal


read_access = require_scope(READ)
write_access = require_scope(WRITE)
Reader = Annotated[Principal, Depends(read_access)]
Writer = Annotated[Principal, Depends(write_access)]
Session = Annotated[Principal, Depends(require_session)]
