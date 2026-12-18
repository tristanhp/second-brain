"""API tokens for scripts and agents: random, shown once, stored as a hash."""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from second_brain.db.models import ApiToken

READ = "notes:read"
WRITE = "notes:write"
SCOPES = frozenset({READ, WRITE})

TOKEN_PREFIX = "sb_"  # noqa: S105
# `last_used_at` is written at most this often per token, so reads stay reads.
LAST_USED_RESOLUTION = timedelta(minutes=1)


class TokenError(Exception):
    """A token request that cannot be met; the message says why."""


def hash_token(raw: str) -> str:
    # The token is 256 random bits, so a fast hash is enough: there is nothing to guess.
    return hashlib.sha256(raw.encode()).hexdigest()


class TokenService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def create(
        self, name: str, scopes: list[str], expires_at: datetime | None = None
    ) -> tuple[str, ApiToken]:
        """Returns the raw token, which is not stored and cannot be shown again."""
        name = name.strip()
        if not 1 <= len(name) <= 64:
            raise TokenError("A token name is 1 to 64 characters")
        unknown = set(scopes) - SCOPES
        if unknown or not scopes:
            raise TokenError(f"Scopes are {', '.join(sorted(SCOPES))}")
        raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
        record = ApiToken(
            name=name,
            prefix=raw[:8],
            token_hash=hash_token(raw),
            scopes=sorted(set(scopes)),
            expires_at=expires_at,
        )
        try:
            async with self._sessions.begin() as session:
                session.add(record)
        except IntegrityError as exc:
            raise TokenError(f"A live token is already named {name!r}") from exc
        return raw, record

    async def list_tokens(self) -> list[ApiToken]:
        """Live tokens first, then revoked ones; newest first within each."""
        async with self._sessions() as session:
            rows = await session.scalars(
                select(ApiToken).order_by(
                    ApiToken.revoked_at.is_not(None), ApiToken.created_at.desc()
                )
            )
            return list(rows)

    async def revoke(self, *, token_id: uuid.UUID | None = None, name: str | None = None) -> bool:
        """Revokes a live token by id or by name. False if there was none."""
        match = ApiToken.id == token_id if token_id else ApiToken.name == name
        async with self._sessions.begin() as session:
            result = await session.execute(
                update(ApiToken)
                .where(match, ApiToken.revoked_at.is_(None))
                .values(revoked_at=func.now())
            )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def authenticate(self, raw: str) -> ApiToken | None:
        """The live, unexpired token behind a bearer value, or None."""
        async with self._sessions.begin() as session:
            token = await session.scalar(
                select(ApiToken).where(
                    ApiToken.token_hash == hash_token(raw),
                    ApiToken.revoked_at.is_(None),
                    or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > func.now()),
                )
            )
            if token is not None:
                await session.execute(
                    update(ApiToken)
                    .where(
                        ApiToken.id == token.id,
                        or_(
                            ApiToken.last_used_at.is_(None),
                            ApiToken.last_used_at < func.now() - LAST_USED_RESOLUTION,
                        ),
                    )
                    .values(last_used_at=func.now())
                )
            return token
