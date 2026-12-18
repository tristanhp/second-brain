"""Login, logout and who-am-I. Login is the only public route besides health."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from second_brain.auth.deps import Caller, Session, check_origin
from second_brain.auth.limiter import LoginLimiter
from second_brain.auth.passwords import verify_password
from second_brain.auth.sessions import SessionService
from second_brain.schemas.auth import LoginRequest, WhoAmI

router = APIRouter(prefix="/auth", tags=["auth"])


def _sessions(request: Request) -> SessionService:
    service: SessionService = request.app.state.sessions
    return service


Sessions = Annotated[SessionService, Depends(_sessions)]


@router.post("/login", status_code=204)
async def login(
    body: LoginRequest, request: Request, response: Response, sessions: Sessions
) -> None:
    """Sets the session cookie. Failed attempts are counted and, past the limit, refused."""
    stored = request.app.state.settings.owner_password_hash
    if not sessions.configured or stored is None:
        raise HTTPException(
            503, "Login is not configured: set OWNER_PASSWORD_HASH and SESSION_SECRET"
        )
    check_origin(request, required=False)
    limiter: LoginLimiter = request.app.state.limiter
    ip = request.client.host if request.client else "unknown"
    wait = await limiter.blocked_for(ip)
    if wait is not None:
        raise HTTPException(429, "Too many failed logins", headers={"Retry-After": str(wait)})
    if not await verify_password(stored.get_secret_value(), body.password.get_secret_value()):
        await limiter.record_failure(ip)
        raise HTTPException(401, "Wrong password")
    sessions.set_cookie(response, await sessions.issue())


@router.post("/logout", status_code=204)
async def logout(_: Session, response: Response, sessions: Sessions) -> None:
    sessions.clear_cookie(response)


@router.post("/logout-everywhere", status_code=204)
async def logout_everywhere(_: Session, response: Response, sessions: Sessions) -> None:
    """Invalidates every session cookie ever issued, on every device."""
    await sessions.revoke_all()
    sessions.clear_cookie(response)


@router.get("/me", response_model=WhoAmI)
async def me(caller: Caller) -> object:
    return {"author": caller.author, "scopes": sorted(caller.scopes), "via": caller.via}
