"""The owner's password check, shared by the login route and the OAuth consent page."""

from fastapi import HTTPException, Request

from second_brain.auth.deps import check_origin
from second_brain.auth.limiter import LoginLimiter
from second_brain.auth.passwords import verify_password
from second_brain.auth.sessions import SessionService


async def check_login(request: Request, password: str) -> None:
    """Raises 503 if login is not configured, 429 past the failure limit, 401 for a wrong
    password. Failed attempts are counted."""
    sessions: SessionService = request.app.state.sessions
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
    if not await verify_password(stored.get_secret_value(), password):
        await limiter.record_failure(ip)
        raise HTTPException(401, "Wrong password")
