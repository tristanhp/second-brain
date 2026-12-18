"""OAuth 2.1 for MCP clients: this app is its own authorization server.

The MCP SDK's handlers do the protocol (registration, PKCE, client authentication, token
requests); this class is the storage and policy behind them, all in Postgres so that nothing
about a grant lives in the process.

A *grant* is one consent by the owner. It issues short-lived access tokens and refresh tokens
that rotate on every use. Presenting a refresh token that was already spent means it was
copied, so the whole grant is revoked. Revoking a grant cuts off every token it issued.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from itsdangerous import BadSignature, URLSafeTimedSerializer
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from second_brain.auth.tokens import SCOPES
from second_brain.config import Settings
from second_brain.db.models import OAuthClient, OAuthCode, OAuthGrant
from second_brain.db.models import OAuthToken as TokenRow

ACCESS_PREFIX = "sbo_"
REFRESH_PREFIX = "sbr_"
ACCESS_TTL = timedelta(hours=1)
# Each rotation issues a new refresh token with a fresh 90 days, so this is an idle limit.
REFRESH_TTL = timedelta(days=90)
CODE_TTL = timedelta(minutes=5)
# How long the owner has between being sent to the consent page and answering it.
REQUEST_MAX_AGE_SECONDS = 15 * 60
# Registration is open, so unapproved clients are bounded and expire.
UNAPPROVED_TTL = timedelta(days=1)
MAX_UNAPPROVED_CLIENTS = 50
LAST_USED_RESOLUTION = timedelta(minutes=1)
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def _hash(raw: str) -> str:
    # Every value hashed here is 256 random bits, so a fast hash is enough.
    return hashlib.sha256(raw.encode()).hexdigest()


def client_name(info: dict[str, Any], client_id: str) -> str:
    """What a client calls itself. Self-reported: shown to the owner, never trusted."""
    return str(info.get("client_name") or client_id)[:64]


@dataclass(frozen=True)
class ConsentRequest:
    """What the owner is asked to approve. It travels in the consent URL, signed, so the
    pending request needs no storage."""

    client_id: str
    scopes: list[str]
    code_challenge: str
    redirect_uri: str
    redirect_uri_provided_explicitly: bool
    resource: str | None
    state: str | None


@dataclass(frozen=True)
class OAuthCaller:
    """A valid access token's holder."""

    grant_id: uuid.UUID
    client_name: str
    scopes: frozenset[str]


@dataclass(frozen=True)
class GrantInfo:
    id: uuid.UUID
    client_id: str
    client_name: str
    scopes: list[str]
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class OAuthService:
    """Implements the SDK's `OAuthAuthorizationServerProvider` over Postgres."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self._sessions = sessions
        self._settings = settings
        secret = settings.session_secret
        self._signer = (
            URLSafeTimedSerializer(secret.get_secret_value(), salt="oauth-consent")
            if secret
            else None
        )

    # ---- Clients ----

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        async with self._sessions() as session:
            info = await session.scalar(
                select(OAuthClient.info).where(OAuthClient.client_id == client_id)
            )
        return OAuthClientInformationFull.model_validate(info) if info else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            parts = urlsplit(str(uri))
            if parts.scheme != "https" and not (
                parts.scheme == "http" and parts.hostname in _LOOPBACK
            ):
                raise RegistrationError(
                    "invalid_redirect_uri", "Redirect URIs must be https, or http on localhost"
                )
        async with self._sessions.begin() as session:
            approved = exists().where(OAuthGrant.client_id == OAuthClient.client_id)
            await session.execute(
                delete(OAuthClient).where(
                    OAuthClient.created_at < func.now() - UNAPPROVED_TTL, ~approved
                )
            )
            waiting = await session.scalar(
                select(func.count()).select_from(OAuthClient).where(~approved)
            )
            if (waiting or 0) >= MAX_UNAPPROVED_CLIENTS:
                raise RegistrationError(
                    "invalid_client_metadata", "Too many clients are waiting for approval"
                )
            # The secret is kept as registered: the SDK compares it to the one presented.
            session.add(
                OAuthClient(
                    client_id=client_info.client_id or "",
                    info=client_info.model_dump(mode="json", exclude_none=True),
                )
            )

    # ---- Authorization: the owner's consent ----

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        """Sends the browser to the consent page. The request rides in the URL, signed."""
        if self._signer is None:
            raise AuthorizeError("server_error", "SESSION_SECRET is not set")
        requested = [s for s in (params.scopes or sorted(SCOPES)) if s in SCOPES]
        if not requested:
            raise AuthorizeError("invalid_scope", f"Scopes are {', '.join(sorted(SCOPES))}")
        request = ConsentRequest(
            client_id=client.client_id or "",
            scopes=requested,
            code_challenge=params.code_challenge,
            redirect_uri=str(params.redirect_uri),
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            state=params.state,
        )
        signed = self._signer.dumps(request.__dict__)
        return construct_redirect_uri(f"{self._settings.public_url}/oauth/consent", request=signed)

    def read_request(self, signed: str) -> ConsentRequest | None:
        """The request in a consent URL, or None if it was altered or is too old."""
        if self._signer is None:
            return None
        try:
            return ConsentRequest(**self._signer.loads(signed, max_age=REQUEST_MAX_AGE_SECONDS))
        except (BadSignature, TypeError):
            return None

    async def approve(self, request: ConsentRequest, scopes: list[str]) -> str:
        """The owner said yes to `scopes` (a subset of what was asked). Returns the URL to
        send the client back to, carrying a one-time code."""
        granted = sorted(set(scopes) & set(request.scopes))
        if not granted:
            raise ValueError("no scope granted")
        code = secrets.token_urlsafe(32)
        async with self._sessions.begin() as session:
            grant = OAuthGrant(
                client_id=request.client_id, scopes=granted, resource=request.resource
            )
            session.add(grant)
            await session.flush()
            session.add(
                OAuthCode(
                    code_hash=_hash(code),
                    grant_id=grant.id,
                    code_challenge=request.code_challenge,
                    redirect_uri=request.redirect_uri,
                    redirect_uri_provided_explicitly=request.redirect_uri_provided_explicitly,
                    expires_at=datetime.now(UTC) + CODE_TTL,
                )
            )
        return construct_redirect_uri(request.redirect_uri, code=code, state=request.state)

    @staticmethod
    def deny(request: ConsentRequest) -> str:
        return construct_redirect_uri(
            request.redirect_uri, error="access_denied", state=request.state
        )

    async def client_label(self, client_id: str) -> str:
        async with self._sessions() as session:
            info = await session.scalar(
                select(OAuthClient.info).where(OAuthClient.client_id == client_id)
            )
        return client_name(info or {}, client_id)

    # ---- Authorization codes ----

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        async with self._sessions() as session:
            row = (
                await session.execute(
                    select(OAuthCode, OAuthGrant)
                    .join(OAuthGrant, OAuthGrant.id == OAuthCode.grant_id)
                    .where(
                        OAuthCode.code_hash == _hash(authorization_code),
                        OAuthGrant.client_id == client.client_id,
                        OAuthGrant.revoked_at.is_(None),
                    )
                )
            ).first()
        if row is None:
            return None
        code, grant = row
        return AuthorizationCode(
            code=authorization_code,
            scopes=list(grant.scopes),
            expires_at=code.expires_at.timestamp(),
            client_id=grant.client_id,
            code_challenge=code.code_challenge,
            redirect_uri=AnyUrl(code.redirect_uri),
            redirect_uri_provided_explicitly=code.redirect_uri_provided_explicitly,
            resource=grant.resource,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        async with self._sessions.begin() as session:
            # Deleting is what makes a code single use, even for two concurrent exchanges.
            grant_id = await session.scalar(
                delete(OAuthCode)
                .where(OAuthCode.code_hash == _hash(authorization_code.code))
                .returning(OAuthCode.grant_id)
            )
            if grant_id is None:
                raise TokenError("invalid_grant", "authorization code already used")
            grant = await session.get(OAuthGrant, grant_id)
            if grant is None or grant.revoked_at is not None:
                raise TokenError("invalid_grant", "the grant was revoked")
            return _issue(session, grant)

    # ---- Refresh tokens ----

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        async with self._sessions.begin() as session:
            row = (
                await session.execute(
                    select(TokenRow, OAuthGrant)
                    .join(OAuthGrant, OAuthGrant.id == TokenRow.grant_id)
                    .where(
                        TokenRow.token_hash == _hash(refresh_token),
                        TokenRow.kind == "refresh",
                        OAuthGrant.client_id == client.client_id,
                    )
                )
            ).first()
            if row is None:
                return None
            token, grant = row
            if grant.revoked_at is not None:
                return None
            if token.spent_at is not None:
                # A spent token only comes back if it was copied. Whoever holds the newer
                # one may be the thief or the owner; either way the grant is over.
                await _revoke(session, grant.id)
                return None
            if token.expires_at <= datetime.now(UTC):
                return None
            return RefreshToken(
                token=refresh_token,
                client_id=grant.client_id,
                scopes=list(grant.scopes),
                expires_at=int(token.expires_at.timestamp()),
                resource=grant.resource,
            )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        digest = _hash(refresh_token.token)
        async with self._sessions.begin() as session:
            grant_id = await session.scalar(
                update(TokenRow)
                .where(TokenRow.token_hash == digest, TokenRow.spent_at.is_(None))
                .values(spent_at=func.now())
                .returning(TokenRow.grant_id)
            )
            if grant_id is None:
                # Lost a race with another use of the same token: that is reuse too.
                stale = await session.scalar(
                    select(TokenRow.grant_id).where(TokenRow.token_hash == digest)
                )
                if stale is not None:
                    await _revoke(session, stale)
                raise TokenError("invalid_grant", "refresh token already used")
            grant = await session.get(OAuthGrant, grant_id)
            if grant is None or grant.revoked_at is not None:
                raise TokenError("invalid_grant", "the grant was revoked")
            # The grant fixes the scopes; a narrower request still gets the grant's tokens.
            return _issue(session, grant)

    # ---- Access tokens ----

    async def load_access_token(self, token: str) -> AccessToken | None:
        async with self._sessions() as session:
            row = await _live_access(session, token)
        if row is None:
            return None
        found, grant = row
        return AccessToken(
            token=token,
            client_id=grant.client_id,
            scopes=list(grant.scopes),
            expires_at=int(found.expires_at.timestamp()),
            resource=grant.resource,
        )

    async def authenticate(self, raw: str) -> OAuthCaller | None:
        """Who an access token belongs to, for the shared bearer check."""
        async with self._sessions.begin() as session:
            row = await _live_access(session, raw)
            if row is None:
                return None
            _, grant = row
            await session.execute(
                update(OAuthGrant)
                .where(
                    OAuthGrant.id == grant.id,
                    or_(
                        OAuthGrant.last_used_at.is_(None),
                        OAuthGrant.last_used_at < func.now() - LAST_USED_RESOLUTION,
                    ),
                )
                .values(last_used_at=func.now())
            )
            info = await session.scalar(
                select(OAuthClient.info).where(OAuthClient.client_id == grant.client_id)
            )
            return OAuthCaller(
                grant.id, client_name(info or {}, grant.client_id), frozenset(grant.scopes)
            )

    # ---- Revocation ----

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        """RFC 7009. Revoking either token of a grant ends the whole grant."""
        async with self._sessions.begin() as session:
            grant_id = await session.scalar(
                select(TokenRow.grant_id).where(TokenRow.token_hash == _hash(token.token))
            )
            if grant_id is not None:
                await _revoke(session, grant_id)

    async def list_grants(self) -> list[GrantInfo]:
        """Live grants first, then revoked ones; newest first within each."""
        async with self._sessions() as session:
            rows = await session.execute(
                select(OAuthGrant, OAuthClient.info)
                .join(OAuthClient, OAuthClient.client_id == OAuthGrant.client_id)
                .order_by(OAuthGrant.revoked_at.is_not(None), OAuthGrant.created_at.desc())
            )
            return [
                GrantInfo(
                    g.id,
                    g.client_id,
                    client_name(info, g.client_id),
                    list(g.scopes),
                    g.created_at,
                    g.last_used_at,
                    g.revoked_at,
                )
                for g, info in rows
            ]

    async def revoke_grant(self, grant_id: uuid.UUID) -> bool:
        """False if there was no live grant with that id."""
        async with self._sessions.begin() as session:
            return await _revoke(session, grant_id)


def _issue(session: AsyncSession, grant: OAuthGrant) -> OAuthToken:
    access = ACCESS_PREFIX + secrets.token_urlsafe(32)
    refresh = REFRESH_PREFIX + secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    session.add_all(
        [
            TokenRow(
                token_hash=_hash(access),
                grant_id=grant.id,
                kind="access",
                expires_at=now + ACCESS_TTL,
            ),
            TokenRow(
                token_hash=_hash(refresh),
                grant_id=grant.id,
                kind="refresh",
                expires_at=now + REFRESH_TTL,
            ),
        ]
    )
    return OAuthToken(
        access_token=access,
        expires_in=int(ACCESS_TTL.total_seconds()),
        scope=" ".join(grant.scopes),
        refresh_token=refresh,
    )


async def _live_access(session: AsyncSession, raw: str) -> tuple[TokenRow, OAuthGrant] | None:
    row = (
        await session.execute(
            select(TokenRow, OAuthGrant)
            .join(OAuthGrant, OAuthGrant.id == TokenRow.grant_id)
            .where(
                TokenRow.token_hash == _hash(raw),
                TokenRow.kind == "access",
                TokenRow.expires_at > func.now(),
                OAuthGrant.revoked_at.is_(None),
            )
        )
    ).first()
    return None if row is None else (row[0], row[1])


async def _revoke(session: AsyncSession, grant_id: uuid.UUID) -> bool:
    result = await session.execute(
        update(OAuthGrant)
        .where(OAuthGrant.id == grant_id, OAuthGrant.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]
