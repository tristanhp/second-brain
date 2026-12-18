"""Session cookies: signed and stateless, plus one epoch number in Postgres.

The cookie holds the epoch it was issued under. Bumping the epoch ("log out everywhere")
makes every older cookie invalid, with no per-session rows to keep.
"""

import time
from dataclasses import dataclass

from fastapi import Response
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from second_brain.config import Settings

COOKIE_NAME = "sb_session"
# A cookie older than this is reissued, so a session in daily use never expires.
RENEW_AFTER_SECONDS = 24 * 3600


@dataclass(frozen=True)
class SessionInfo:
    age_seconds: float


class SessionService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self._sessions = sessions
        self._settings = settings
        secret = settings.session_secret
        self._signer = (
            URLSafeTimedSerializer(secret.get_secret_value(), salt="session") if secret else None
        )

    @property
    def configured(self) -> bool:
        """Whether a password hash and a signing secret are set. Without them nobody logs in."""
        return self._signer is not None and self._settings.owner_password_hash is not None

    async def _epoch(self) -> int:
        async with self._sessions() as session:
            return int(
                (await session.execute(text("SELECT session_epoch FROM auth_state"))).scalar_one()
            )

    async def issue(self) -> str:
        if self._signer is None:
            raise RuntimeError("SESSION_SECRET is not set")
        return str(self._signer.dumps({"e": await self._epoch()}))

    async def verify(self, cookie: str) -> SessionInfo | None:
        if self._signer is None:
            return None
        try:
            data, issued = self._signer.loads(
                cookie, max_age=self._settings.session_days * 86400, return_timestamp=True
            )
        except BadSignature:
            return None
        if not isinstance(data, dict) or data.get("e") != await self._epoch():
            return None
        return SessionInfo(age_seconds=time.time() - issued.timestamp())

    async def revoke_all(self) -> None:
        async with self._sessions.begin() as session:
            await session.execute(text("UPDATE auth_state SET session_epoch = session_epoch + 1"))

    def set_cookie(self, response: Response, value: str) -> None:
        response.set_cookie(
            COOKIE_NAME,
            value,
            max_age=self._settings.session_days * 86400,
            httponly=True,
            secure=self._settings.cookie_secure,
            samesite="lax",
            path="/",
        )

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(
            COOKIE_NAME,
            httponly=True,
            secure=self._settings.cookie_secure,
            samesite="lax",
            path="/",
        )
