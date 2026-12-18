"""Authentication: sessions, API tokens, the login limit and the guard on every route."""

import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Response
from sqlalchemy import text

from second_brain.auth.sessions import COOKIE_NAME, SessionService
from second_brain.auth.tokens import READ, WRITE
from second_brain.cli import main
from second_brain.config import Settings, get_settings
from second_brain.main import create_app
from tests.conftest import ORIGIN, PASSWORD, SESSION_SECRET

# The routes that need no credentials. Anything else must answer 401 without them. (The
# interactive docs are public too, but are not API operations.)
PUBLIC = {
    ("GET", "/health"),
    ("POST", "/auth/login"),
}
NOTE = {"content": "the boiler is serviced every autumn"}


def _routes(app: FastAPI) -> list[tuple[str, str]]:
    """Every operation in the API schema. `app.routes` would hide the included routers."""
    found = []
    for template, operations in app.openapi()["paths"].items():
        path = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), template)
        found += [(method.upper(), path) for method in operations]
    return found


async def _token(app: FastAPI, *scopes: str, name: str = "script", **kwargs: Any) -> dict[str, str]:
    raw, _ = await app.state.tokens.create(name, list(scopes or [READ]), **kwargs)
    return {"Authorization": f"Bearer {raw}"}


async def test_every_route_but_the_public_ones_rejects_anonymous_calls(
    app: FastAPI, anonymous: httpx.AsyncClient
) -> None:
    routes = _routes(app)
    # A guard against this test going blind: the schema must list the real routes.
    assert {("GET", "/health"), ("POST", "/notes"), ("POST", "/ask")} <= set(routes)
    for method, path in routes:
        if (method, path) in PUBLIC:
            continue
        response = await anonymous.request(method, path)
        assert response.status_code == 401, f"{method} {path} answered {response.status_code}"
        assert response.headers["www-authenticate"] == "Bearer"


async def test_a_session_and_a_token_both_reach_the_routes(
    client: httpx.AsyncClient, anonymous: httpx.AsyncClient, app: FastAPI
) -> None:
    token = await _token(app, READ, WRITE)
    created = (await client.post("/notes", json=NOTE)).json()
    for caller in (client, httpx.AsyncClient(transport=anonymous._transport, base_url=ORIGIN)):
        headers = token if caller is not client else {}
        assert (await caller.get("/notes", headers=headers)).status_code == 200
        assert (await caller.get(f"/notes/{created['id']}", headers=headers)).status_code == 200
        assert (
            await caller.get("/search", params={"q": "boiler"}, headers=headers)
        ).status_code == 200
        ask = await caller.post("/ask", json={"question": "boiler?"}, headers=headers)
        assert ask.status_code == 200


async def test_scopes_limit_what_a_token_can_do(app: FastAPI, anonymous: httpx.AsyncClient) -> None:
    reader = await _token(app, READ, name="reader")
    writer = await _token(app, WRITE, name="writer")
    created = (await anonymous.post("/notes", json=NOTE, headers=writer)).json()
    note = f"/notes/{created['id']}"

    assert (await anonymous.get("/notes", headers=reader)).status_code == 200
    assert (
        await anonymous.post("/ask", json={"question": "boiler"}, headers=reader)
    ).status_code == 200
    for method, path in [
        ("POST", "/notes"),
        ("PUT", note),
        ("DELETE", note),
        ("POST", f"{note}/restore"),
    ]:
        response = await anonymous.request(method, path, json=NOTE, headers=reader)
        assert response.status_code == 403, f"{method} {path}"
        assert "notes:write" in response.json()["detail"]
    for path in ["/notes", note, f"{note}/versions", "/search?q=boiler"]:
        assert (await anonymous.get(path, headers=writer)).status_code == 403, path


async def test_writes_record_who_made_them(client: httpx.AsyncClient, app: FastAPI) -> None:
    by_owner = (await client.post("/notes", json=NOTE)).json()
    headers = await _token(app, READ, WRITE, name="phone")
    edit = {**NOTE, "content": "serviced every spring", "base_version": 1}
    await client.put(f"/notes/{by_owner['id']}", json=edit, headers=headers)

    versions = (await client.get(f"/notes/{by_owner['id']}/versions")).json()
    assert sorted(v["author"] for v in versions) == ["owner", "token:phone"]


@pytest.mark.parametrize(
    "header",
    ["Bearer sb_not-a-real-token", "Basic abc", "Bearer", "sb_raw-without-scheme"],
)
async def test_a_bad_authorization_header_is_refused_even_with_a_session(
    client: httpx.AsyncClient, header: str
) -> None:
    response = await client.get("/notes", headers={"Authorization": header})
    assert response.status_code == 401


async def test_revoked_and_expired_tokens_stop_working(
    app: FastAPI, anonymous: httpx.AsyncClient, client: httpx.AsyncClient
) -> None:
    live = await _token(app, name="live")
    expired = await _token(app, name="old", expires_at=datetime.now(UTC) - timedelta(seconds=1))
    assert (await anonymous.get("/notes", headers=live)).status_code == 200
    assert (await anonymous.get("/notes", headers=expired)).status_code == 401

    assert await app.state.tokens.revoke(name="live")
    assert (await anonymous.get("/notes", headers=live)).status_code == 401
    assert not await app.state.tokens.revoke(name="live")


async def test_last_used_is_written_once_a_minute(
    app: FastAPI, anonymous: httpx.AsyncClient
) -> None:
    headers = await _token(app)

    async def last_used() -> datetime | None:
        return (await app.state.tokens.list_tokens())[0].last_used_at

    assert await last_used() is None
    await anonymous.get("/notes", headers=headers)
    first = await last_used()
    assert first is not None
    await anonymous.get("/notes", headers=headers)
    assert await last_used() == first
    async with app.state.engine.begin() as conn:
        await conn.execute(
            text("UPDATE api_tokens SET last_used_at = now() - interval '2 minutes'")
        )
    await anonymous.get("/notes", headers=headers)
    assert await last_used() > first


async def test_a_token_is_stored_only_as_a_hash(app: FastAPI) -> None:
    raw, record = await app.state.tokens.create("one", [READ])
    assert raw.startswith("sb_") and raw[:8] == record.prefix
    async with app.state.engine.connect() as conn:
        row = (await conn.execute(text("SELECT token_hash FROM api_tokens"))).scalar_one()
    assert raw not in row and row != raw


# --- login -----------------------------------------------------------------------------


async def test_login_sets_a_session_cookie(anonymous: httpx.AsyncClient) -> None:
    response = await anonymous.post("/auth/login", json={"password": PASSWORD})
    assert response.status_code == 204
    cookie = response.headers["set-cookie"].lower()
    assert f"{COOKIE_NAME}=" in cookie and "httponly" in cookie and "samesite=lax" in cookie

    me = await anonymous.get("/auth/me")
    assert me.json() == {"author": "owner", "scopes": [READ, WRITE], "via": "session"}


async def test_the_cookie_is_secure_unless_turned_off(app: FastAPI) -> None:
    service = SessionService(app.state.session_factory, Settings(session_secret=SESSION_SECRET))
    response = Response()
    service.set_cookie(response, await app.state.sessions.issue())
    assert "secure" in response.headers["set-cookie"].lower()


async def test_a_wrong_password_is_refused(anonymous: httpx.AsyncClient) -> None:
    response = await anonymous.post("/auth/login", json={"password": "nope"})
    assert response.status_code == 401
    assert COOKIE_NAME not in response.headers.get("set-cookie", "")
    assert (await anonymous.get("/notes")).status_code == 401


async def test_login_is_refused_until_it_is_configured(database_url: str) -> None:
    bare = create_app(Settings(database_url=database_url), run_worker=False)
    async with (
        bare.router.lifespan_context(bare),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=bare), base_url=ORIGIN) as c,
    ):
        response = await c.post("/auth/login", json={"password": PASSWORD})
    assert response.status_code == 503
    assert "OWNER_PASSWORD_HASH" in response.json()["detail"]


def test_a_blank_secret_in_the_environment_counts_as_unset() -> None:
    settings = Settings(owner_password_hash="", session_secret="")  # type: ignore[arg-type]
    assert settings.owner_password_hash is None and settings.session_secret is None


async def test_five_failed_logins_lock_one_ip_out_even_with_the_right_password(
    anonymous: httpx.AsyncClient,
) -> None:
    for _ in range(5):
        assert (await anonymous.post("/auth/login", json={"password": "no"})).status_code == 401
    locked = await anonymous.post("/auth/login", json={"password": PASSWORD})
    assert locked.status_code == 429
    assert 1 <= int(locked.headers["retry-after"]) <= 15 * 60


async def test_the_overall_limit_holds_when_attempts_come_from_many_addresses(
    app: FastAPI, anonymous: httpx.AsyncClient
) -> None:
    for i in range(20):
        await app.state.limiter.record_failure(f"203.0.113.{i}")
    locked = await anonymous.post("/auth/login", json={"password": PASSWORD})
    assert locked.status_code == 429


async def test_old_failures_stop_counting(app: FastAPI, anonymous: httpx.AsyncClient) -> None:
    for _ in range(5):
        await anonymous.post("/auth/login", json={"password": "no"})
    async with app.state.engine.begin() as conn:
        await conn.execute(
            text("UPDATE login_attempts SET attempted_at = now() - interval '16 minutes'")
        )
    assert (await anonymous.post("/auth/login", json={"password": PASSWORD})).status_code == 204


# --- sessions --------------------------------------------------------------------------


async def test_a_tampered_cookie_is_refused(anonymous: httpx.AsyncClient) -> None:
    anonymous.cookies.set(COOKIE_NAME, "x.y.z")
    assert (await anonymous.get("/notes")).status_code == 401


async def test_logout_clears_the_cookie(client: httpx.AsyncClient) -> None:
    response = await client.post("/auth/logout")
    assert response.status_code == 204
    assert "max-age=0" in response.headers["set-cookie"].lower()


async def test_logout_everywhere_kills_every_cookie_issued_before(
    app: FastAPI, client: httpx.AsyncClient, anonymous: httpx.AsyncClient
) -> None:
    other_device = await app.state.sessions.issue()
    assert (await client.post("/auth/logout-everywhere")).status_code == 204

    anonymous.cookies.set(COOKIE_NAME, other_device)
    assert (await anonymous.get("/notes")).status_code == 401
    anonymous.cookies.clear()
    assert (await anonymous.post("/auth/login", json={"password": PASSWORD})).status_code == 204
    assert (await anonymous.get("/notes")).status_code == 200


async def test_a_session_in_use_is_renewed_and_an_old_one_expires(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    original = client.cookies[COOKIE_NAME]
    monkeypatch.setattr(time, "time", lambda: now + 2 * 86400)
    renewed = await client.get("/auth/me")
    assert renewed.status_code == 200 and COOKIE_NAME in renewed.headers["set-cookie"]

    # The renewed cookie lasts 30 days from now; the original is 31 days old and is not.
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, original)

    monkeypatch.setattr(time, "time", lambda: now + 31 * 86400)
    assert (await client.get("/auth/me")).status_code == 401


# --- CSRF ------------------------------------------------------------------------------


@pytest.mark.parametrize("origin", ["http://evil.example", "null", None])
async def test_a_cookie_write_from_another_origin_is_refused(
    client: httpx.AsyncClient, origin: str | None
) -> None:
    headers: dict[str, Any] = {"Origin": origin}
    if origin is None:
        del client.headers["Origin"]
        headers = {}
    response = await client.post("/notes", json=NOTE, headers=headers)
    assert response.status_code == 403
    assert (
        await client.get("/notes", headers={"Origin": "http://evil.example"})
    ).status_code == 200


async def test_a_token_write_does_not_need_an_origin(
    app: FastAPI, anonymous: httpx.AsyncClient
) -> None:
    headers = await _token(app, WRITE)
    del anonymous.headers["Origin"]
    assert (await anonymous.post("/notes", json=NOTE, headers=headers)).status_code == 201


async def test_login_from_another_origin_is_refused(anonymous: httpx.AsyncClient) -> None:
    response = await anonymous.post(
        "/auth/login", json={"password": PASSWORD}, headers={"Origin": "http://evil.example"}
    )
    assert response.status_code == 403


# --- token management ------------------------------------------------------------------


async def test_the_owner_creates_lists_and_revokes_tokens(
    client: httpx.AsyncClient, anonymous: httpx.AsyncClient
) -> None:
    made = await client.post("/tokens", json={"name": "laptop", "expires_in_days": 90})
    assert made.status_code == 201
    body = made.json()
    assert body["scopes"] == [READ] and body["expires_at"] and body["token"].startswith("sb_")

    listed = (await client.get("/tokens")).json()
    assert [t["name"] for t in listed] == ["laptop"]
    assert "token" not in listed[0] and "token_hash" not in listed[0]

    bearer = {"Authorization": f"Bearer {body['token']}"}
    assert (await client.get("/notes", headers=bearer)).status_code == 200
    assert (await client.delete(f"/tokens/{body['id']}")).status_code == 204
    assert (await client.get("/notes", headers=bearer)).status_code == 401
    assert (await client.delete(f"/tokens/{body['id']}")).status_code == 404
    # A revoked token gives its name back.
    assert (await client.post("/tokens", json={"name": "laptop"})).status_code == 201


@pytest.mark.parametrize(
    "body",
    [{"name": "a", "scopes": ["admin"]}, {"name": "a", "scopes": []}, {"name": ""}],
)
async def test_bad_token_requests_are_422(client: httpx.AsyncClient, body: dict[str, Any]) -> None:
    assert (await client.post("/tokens", json=body)).status_code == 422


async def test_two_live_tokens_cannot_share_a_name(client: httpx.AsyncClient) -> None:
    assert (await client.post("/tokens", json={"name": "dup"})).status_code == 201
    assert (await client.post("/tokens", json={"name": "dup"})).status_code == 422


async def test_a_token_cannot_manage_tokens_or_sessions(
    app: FastAPI, anonymous: httpx.AsyncClient
) -> None:
    headers = await _token(app, READ, WRITE)
    for method, path in [
        ("POST", "/tokens"),
        ("GET", "/tokens"),
        ("DELETE", f"/tokens/{uuid.uuid4()}"),
        ("POST", "/auth/logout"),
        ("POST", "/auth/logout-everywhere"),
    ]:
        response = await anonymous.request(method, path, json={"name": "x"}, headers=headers)
        assert response.status_code == 403, f"{method} {path}"


# --- command line ----------------------------------------------------------------------


def test_the_cli_manages_tokens(
    database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    try:
        assert main(["token", "create", "cli-script", "--write", "--expires-in", "90d"]) == 0
        created = capsys.readouterr().out
        assert "notes:read, notes:write" in created and "Token, shown once: sb_" in created
        assert main(["token", "create", "cli-script"]) == 1
        assert "already named" in capsys.readouterr().err

        assert main(["token", "list"]) == 0
        assert "cli-script" in capsys.readouterr().out
        assert main(["token", "revoke", "cli-script"]) == 0
        assert main(["token", "revoke", "cli-script"]) == 1
        assert main(["logout-everywhere"]) == 0
    finally:
        get_settings.cache_clear()
        with pytest.MonkeyPatch.context() as m:
            m.setenv("DATABASE_URL", database_url)


def test_set_password_prints_a_hash_that_verifies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from argon2 import PasswordHasher

    monkeypatch.setattr("getpass.getpass", lambda prompt: "a long enough password")
    assert main(["set-password"]) == 0
    line = next(
        row
        for row in capsys.readouterr().out.splitlines()
        if row.startswith("OWNER_PASSWORD_HASH=")
    )
    assert line.endswith("'") and "='$argon2" in line
    assert PasswordHasher().verify(line.split("='", 1)[1][:-1], "a long enough password")

    monkeypatch.setattr("getpass.getpass", lambda prompt: "short")
    assert main(["set-password"]) == 1
