"""Login rate limit: failed attempts counted in Postgres over a sliding window.

A table rather than memory, so the count survives restarts and is shared by containers
(design rule 8). Two limits: one per IP, and one overall, which holds even when the
attempts come from many addresses.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from second_brain.config import Settings

_WAIT = text(
    """
    SELECT CEIL(EXTRACT(EPOCH FROM (attempted_at + make_interval(mins => :window) - now())))
    FROM login_attempts
    WHERE attempted_at > now() - make_interval(mins => :window)
      AND (CAST(:ip AS text) IS NULL OR ip = :ip)
    ORDER BY attempted_at OFFSET :excess LIMIT 1
    """
)
_COUNT = text(
    """
    SELECT count(*) FROM login_attempts
    WHERE attempted_at > now() - make_interval(mins => :window)
      AND (CAST(:ip AS text) IS NULL OR ip = :ip)
    """
)


class LoginLimiter:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self._sessions = sessions
        self._per_ip = settings.login_attempts_per_ip
        self._total = settings.login_attempts_total
        self._window = settings.login_window_minutes

    async def blocked_for(self, ip: str) -> int | None:
        """Seconds until a login from `ip` may be tried again, or None if it may be tried now."""
        waits = []
        async with self._sessions() as session:
            for scope, limit in ((ip, self._per_ip), (None, self._total)):
                params = {"window": self._window, "ip": scope}
                count = (await session.execute(_COUNT, params)).scalar_one()
                if count >= limit:
                    # The attempt whose expiry brings the count back under the limit.
                    wait = await session.execute(_WAIT, {**params, "excess": count - limit})
                    waits.append(max(1, int(wait.scalar_one())))
        return max(waits) if waits else None

    async def record_failure(self, ip: str) -> None:
        async with self._sessions.begin() as session:
            await session.execute(
                text(
                    "DELETE FROM login_attempts "
                    "WHERE attempted_at <= now() - make_interval(mins => :w)"
                ),
                {"w": self._window},
            )
            await session.execute(text("INSERT INTO login_attempts (ip) VALUES (:ip)"), {"ip": ip})
