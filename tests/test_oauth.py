"""OAuth for MCP clients, from registration to revocation, as a connector would run it:
dynamic registration, the owner logging in and consenting in a browser, a PKCE code exchange,
then calls to /mcp. Real Postgres throughout; the SDK's own handlers and our storage together."""

import base64
import hashlib
import re
import secrets
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from second_brain.auth.tokens import READ, WRITE
from tests.conftest import ORIGIN, PASSWORD
from tests.test_mcp import call, rpc

REDIRECT = "https://claude.example/callback"


@pytest.fixture
async def browser(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """The owner's browser: it keeps cookies, and sends the Origin a browser would."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers={"Origin": ORIGIN}
    ) as c:
        yield c


async def register(
    client: httpx.AsyncClient,
    *,
    name: str = "Claude",
    method: str = "none",
    redirect: str = REDIRECT,
) -> dict[str, Any]:
    response = await client.post(
        "/register",
        json={
            "redirect_uris": [redirect],
            "client_name": name,
            "token_endpoint_auth_method": method,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


async def start(
    client: httpx.AsyncClient, info: dict[str, Any], challenge: str, scope: str | None = None
) -> str:
    """The consent URL the client's /authorize call sends the browser to."""
    query = {
        "response_type": "code",
        "client_id": info["client_id"],
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz",
    }
    if scope:
        query["scope"] = scope
    response = await client.get("/authorize", params=query)
    assert response.status_code == 302, response.text
    location = urlsplit(response.headers["location"])
    assert location.path == "/oauth/consent"
    return f"{location.path}?{location.query}"


async def log_in(browser: httpx.AsyncClient, consent_url: str) -> None:
    page = await browser.get(consent_url)
    assert "type=password" in page.text
    request = parse_qs(urlsplit(consent_url).query)["request"][0]
    response = await browser.post(
        "/oauth/consent", data={"request": request, "action": "login", "password": PASSWORD}
    )
    assert response.status_code == 303


async def consent(
    browser: httpx.AsyncClient, consent_url: str, *scopes: str, action: str = "approve"
) -> dict[str, list[str]]:
    """Answers the consent page; returns what the client's redirect URI receives."""
    request = parse_qs(urlsplit(consent_url).query)["request"][0]
    response = await browser.post(
        "/oauth/consent", data={"request": request, "action": action, "scope": list(scopes)}
    )
    assert response.status_code == 303, response.text
    target = urlsplit(response.headers["location"])
    assert f"{target.scheme}://{target.netloc}{target.path}" == REDIRECT
    return parse_qs(target.query)


async def connect(
    app: FastAPI,
    client: httpx.AsyncClient,
    browser: httpx.AsyncClient,
    *scopes: str,
    name: str = "Claude",
    method: str = "none",
) -> dict[str, Any]:
    """A whole connector flow. Returns the client info, the verifier and the token response."""
    info = await register(client, name=name, method=method)
    verifier, challenge = pkce()
    url = await start(client, info, challenge)
    await log_in(browser, url)
    received = await consent(browser, url, *(scopes or (READ, WRITE)))
    assert received["state"] == ["xyz"]
    token = await client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": received["code"][0],
            "redirect_uri": REDIRECT,
            "client_id": info["client_id"],
            "client_secret": info.get("client_secret") or "",
            "code_verifier": verifier,
        },
    )
    assert token.status_code == 200, token.text
    return {"info": info, "verifier": verifier, "tokens": token.json()}


def refresh_form(connected: dict[str, Any], refresh: str | None = None) -> dict[str, str]:
    info = connected["info"]
    return {
        "grant_type": "refresh_token",
        "refresh_token": refresh or connected["tokens"]["refresh_token"],
        "client_id": info["client_id"],
        "client_secret": info.get("client_secret") or "",
    }


# ---- The whole flow ----


async def test_a_connector_completes_the_flow_and_captures_a_note(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    connected = await connect(app, anonymous, browser)
    tokens = connected["tokens"]

    assert tokens["token_type"] == "Bearer"  # noqa: S105
    assert tokens["expires_in"] == 3600
    assert set(tokens["scope"].split()) == {READ, WRITE}
    assert tokens["access_token"].startswith("sbo_")

    bearer = tokens["access_token"]
    saved = await call(anonymous, bearer, "capture", content="from the phone", tags=["inbox"])
    assert saved["structuredContent"]["created"] is True
    listed = await call(anonymous, bearer, "list_notes")
    assert listed["structuredContent"]["total"] == 1
    # The author is the credential: the app's name is only a label on it.
    async with app.state.engine.connect() as conn:
        authors = (await conn.execute(text("SELECT author FROM note_versions"))).scalars().all()
    assert authors == ["oauth:Claude"]


async def test_oauth_tokens_work_on_mcp_and_nowhere_else(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    bearer = (await connect(app, anonymous, browser))["tokens"]["access_token"]

    assert (await rpc(anonymous, "tools/list", {}, bearer)).status_code == 200
    for path in ("/notes", "/oauth/grants", "/auth/me"):
        response = await anonymous.get(path, headers={"Authorization": f"Bearer {bearer}"})
        assert response.status_code == 401, path


async def test_the_owner_can_leave_a_scope_unticked(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    connected = await connect(app, anonymous, browser, READ)
    bearer = connected["tokens"]["access_token"]

    assert connected["tokens"]["scope"] == READ
    refused = await call(anonymous, bearer, "capture", content="no")
    assert refused["isError"] is True
    assert WRITE in refused["content"][0]["text"]
    assert (await call(anonymous, bearer, "list_notes"))["structuredContent"]["total"] == 0


async def test_a_confidential_client_authenticates_with_its_secret(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    connected = await connect(app, anonymous, browser, method="client_secret_post")
    assert connected["info"]["client_secret"]
    wrong = {**refresh_form(connected), "client_secret": "nope"}
    assert (await anonymous.post("/token", data=wrong)).status_code == 401


# ---- Discovery ----


async def test_discovery_documents_describe_the_flow(anonymous: httpx.AsyncClient) -> None:
    server = (await anonymous.get("/.well-known/oauth-authorization-server")).json()
    assert server["issuer"] == "http://localhost:8000/"
    assert server["authorization_endpoint"].endswith("/authorize")
    assert server["registration_endpoint"].endswith("/register")
    assert server["revocation_endpoint"].endswith("/revoke")
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert set(server["scopes_supported"]) == {READ, WRITE}

    resource = (await anonymous.get("/.well-known/oauth-protected-resource/mcp")).json()
    assert resource["resource"].rstrip("/") == "http://localhost:8000/mcp"
    assert [s.rstrip("/") for s in resource["authorization_servers"]] == ["http://localhost:8000"]


# ---- The browser step ----


async def test_consent_needs_the_owner_to_log_in(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info = await register(anonymous, name="Claude")
    _, challenge = pkce()
    url = await start(anonymous, info, challenge)
    request = parse_qs(urlsplit(url).query)["request"][0]

    page = await browser.get(url)
    assert "type=password" in page.text
    assert "Connect an app" not in page.text

    wrong = await browser.post(
        "/oauth/consent", data={"request": request, "action": "login", "password": "wrong"}
    )
    assert wrong.status_code == 401
    # Approving without a session is refused, whatever the form says.
    sneaky = await browser.post(
        "/oauth/consent", data={"request": request, "action": "approve", "scope": [READ]}
    )
    assert sneaky.status_code == 401
    assert "location" not in sneaky.headers

    await log_in(browser, url)
    page = await browser.get(url)
    assert "Connect an app" in page.text
    assert "Claude" in page.text
    assert "claude.example" in page.text  # where the owner is sent back to


async def test_wrong_passwords_are_rate_limited_on_the_consent_page(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info = await register(anonymous)
    url = await start(anonymous, info, pkce()[1])
    request = parse_qs(urlsplit(url).query)["request"][0]
    form = {"request": request, "action": "login", "password": "wrong"}

    statuses = [(await browser.post("/oauth/consent", data=form)).status_code for _ in range(6)]

    assert statuses == [401] * 5 + [429]


async def test_a_cross_site_form_cannot_approve(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info = await register(anonymous)
    url = await start(anonymous, info, pkce()[1])
    await log_in(browser, url)
    request = parse_qs(urlsplit(url).query)["request"][0]

    response = await browser.post(
        "/oauth/consent",
        data={"request": request, "action": "approve", "scope": [READ]},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert "location" not in response.headers


async def test_denying_sends_the_client_an_access_denied_error(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info = await register(anonymous)
    url = await start(anonymous, info, pkce()[1])
    await log_in(browser, url)

    received = await consent(browser, url, action="deny")

    assert received == {"error": ["access_denied"], "state": ["xyz"]}


async def test_approving_with_nothing_ticked_asks_again(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info = await register(anonymous)
    url = await start(anonymous, info, pkce()[1])
    await log_in(browser, url)
    request = parse_qs(urlsplit(url).query)["request"][0]

    response = await browser.post("/oauth/consent", data={"request": request, "action": "approve"})

    assert response.status_code == 200
    assert "Choose at least one permission" in response.text


async def test_a_tampered_request_is_refused(
    anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info = await register(anonymous)
    url = await start(anonymous, info, pkce()[1])
    forged = re.sub(r"request=(.)", lambda m: "request=" + ("a" if m[1] != "a" else "b"), url)

    assert (await browser.get(forged)).status_code == 400
    assert (await browser.post("/oauth/consent", data={"request": "junk"})).status_code == 400


async def test_the_consent_page_escapes_what_a_client_calls_itself(
    anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info = await register(anonymous, name="<script>alert(1)</script>")
    url = await start(anonymous, info, pkce()[1])
    await log_in(browser, url)

    page = await browser.get(url)

    assert "<script>alert" not in page.text
    assert "&lt;script&gt;" in page.text
    assert page.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"


# ---- The code exchange ----


async def test_a_code_works_once_and_only_with_its_verifier(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info = await register(anonymous)
    verifier, challenge = pkce()
    url = await start(anonymous, info, challenge)
    await log_in(browser, url)
    code = (await consent(browser, url, READ))["code"][0]
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT,
        "client_id": info["client_id"],
    }

    wrong = await anonymous.post("/token", data={**form, "code_verifier": pkce()[0]})
    assert (wrong.status_code, wrong.json()["error"]) == (400, "invalid_grant")
    good = await anonymous.post("/token", data={**form, "code_verifier": verifier})
    assert good.status_code == 200
    again = await anonymous.post("/token", data={**form, "code_verifier": verifier})
    assert (again.status_code, again.json()["error"]) == (400, "invalid_grant")


async def test_a_code_belongs_to_the_client_it_was_issued_to(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info, other = await register(anonymous), await register(anonymous, name="Other")
    verifier, challenge = pkce()
    url = await start(anonymous, info, challenge)
    await log_in(browser, url)
    code = (await consent(browser, url, READ))["code"][0]

    stolen = await anonymous.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": other["client_id"],
            "code_verifier": verifier,
        },
    )

    assert stolen.status_code == 400


async def test_an_expired_code_is_refused(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    info = await register(anonymous)
    verifier, challenge = pkce()
    url = await start(anonymous, info, challenge)
    await log_in(browser, url)
    code = (await consent(browser, url, READ))["code"][0]
    async with app.state.engine.begin() as conn:
        await conn.execute(text("UPDATE oauth_codes SET expires_at = now() - interval '1 second'"))

    response = await anonymous.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": info["client_id"],
            "code_verifier": verifier,
        },
    )

    assert (response.status_code, response.json()["error"]) == (400, "invalid_grant")


# ---- Refresh tokens ----


async def test_a_refresh_token_rotates_both_tokens(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    connected = await connect(app, anonymous, browser)
    first = connected["tokens"]

    response = await anonymous.post("/token", data=refresh_form(connected))

    assert response.status_code == 200
    second = response.json()
    assert second["access_token"] != first["access_token"]
    assert second["refresh_token"] != first["refresh_token"]
    assert (await rpc(anonymous, "tools/list", {}, second["access_token"])).status_code == 200
    # The rotated pair keeps working in turn.
    third = await anonymous.post("/token", data=refresh_form(connected, second["refresh_token"]))
    assert third.status_code == 200


async def test_reusing_a_spent_refresh_token_revokes_the_whole_grant(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    connected = await connect(app, anonymous, browser)
    spent = connected["tokens"]["refresh_token"]
    newest = (await anonymous.post("/token", data=refresh_form(connected))).json()

    replay = await anonymous.post("/token", data=refresh_form(connected, spent))

    assert (replay.status_code, replay.json()["error"]) == (400, "invalid_grant")
    # The owner's newer tokens died with it: the copy and the original are indistinguishable.
    assert (await rpc(anonymous, "tools/list", {}, newest["access_token"])).status_code == 401
    after = await anonymous.post("/token", data=refresh_form(connected, newest["refresh_token"]))
    assert after.status_code == 400


async def test_expired_tokens_stop_working(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    connected = await connect(app, anonymous, browser)
    bearer = connected["tokens"]["access_token"]
    async with app.state.engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE oauth_tokens SET expires_at = now() - interval '1 second' "
                "WHERE kind = 'access'"
            )
        )
    assert (await rpc(anonymous, "tools/list", {}, bearer)).status_code == 401

    # The refresh token outlives the access token: that is its job.
    assert (await anonymous.post("/token", data=refresh_form(connected))).status_code == 200
    async with app.state.engine.begin() as conn:
        await conn.execute(text("UPDATE oauth_tokens SET expires_at = now() - interval '1 second'"))
    late = await anonymous.post("/token", data=refresh_form(connected))
    assert (late.status_code, late.json()["error"]) == (400, "invalid_grant")


async def test_token_lifetimes_follow_the_plan(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    await connect(app, anonymous, browser)
    async with app.state.engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT kind, round(extract(epoch FROM expires_at - created_at) / 3600) "
                "FROM oauth_tokens"
            )
        )
    assert dict(rows.all()) == {"access": 1, "refresh": 90 * 24}


# ---- Revocation ----


async def test_a_client_revokes_its_own_grant_over_rfc_7009(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    connected = await connect(app, anonymous, browser)
    tokens, info = connected["tokens"], connected["info"]

    response = await anonymous.post(
        "/revoke",
        data={
            "token": tokens["refresh_token"],
            "client_id": info["client_id"],
            "client_secret": "",
        },
    )

    assert response.status_code == 200
    # Revoking one token of a grant ends the grant, so the access token dies too.
    assert (await rpc(anonymous, "tools/list", {}, tokens["access_token"])).status_code == 401


async def test_another_client_cannot_revoke_a_grant(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    connected = await connect(app, anonymous, browser)
    other = await register(anonymous, name="Other")

    await anonymous.post(
        "/revoke",
        data={
            "token": connected["tokens"]["access_token"],
            "client_id": other["client_id"],
            "client_secret": "",
        },
    )

    bearer = connected["tokens"]["access_token"]
    assert (await rpc(anonymous, "tools/list", {}, bearer)).status_code == 200


async def test_the_owner_lists_and_revokes_grants(
    app: FastAPI,
    anonymous: httpx.AsyncClient,
    browser: httpx.AsyncClient,
    client: httpx.AsyncClient,
) -> None:
    connected = await connect(app, anonymous, browser, name="Claude on my phone")
    bearer = connected["tokens"]["access_token"]
    await rpc(anonymous, "tools/list", {}, bearer)

    grants = (await client.get("/oauth/grants")).json()
    assert [g["client_name"] for g in grants] == ["Claude on my phone"]
    assert set(grants[0]["scopes"]) == {READ, WRITE}
    assert grants[0]["last_used_at"] and not grants[0]["revoked_at"]

    assert (await client.delete(f"/oauth/grants/{grants[0]['id']}")).status_code == 204
    assert (await rpc(anonymous, "tools/list", {}, bearer)).status_code == 401
    assert (await client.delete(f"/oauth/grants/{grants[0]['id']}")).status_code == 404
    assert (await client.get("/oauth/grants")).json()[0]["revoked_at"]


async def test_grants_need_the_owners_session(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    connected = await connect(app, anonymous, browser)
    raw, _ = await app.state.tokens.create("script", [READ, WRITE])
    api_token = {"Authorization": f"Bearer {raw}"}
    grant = "00000000-0000-0000-0000-000000000000"

    assert (await anonymous.get("/oauth/grants")).status_code == 401
    assert (await anonymous.get("/oauth/grants", headers=api_token)).status_code == 403
    assert (await anonymous.delete(f"/oauth/grants/{grant}", headers=api_token)).status_code == 403
    # The connector cannot revoke or widen itself through the owner's endpoints either.
    oauth_bearer = {"Authorization": f"Bearer {connected['tokens']['access_token']}"}
    assert (await anonymous.get("/oauth/grants", headers=oauth_bearer)).status_code == 401


# ---- Registration ----


@pytest.mark.parametrize(
    "redirect", ["http://evil.example/cb", "ftp://x.example/cb", "javascript:alert(1)"]
)
async def test_redirect_uris_must_be_https_or_loopback(
    anonymous: httpx.AsyncClient, redirect: str
) -> None:
    response = await anonymous.post(
        "/register", json={"redirect_uris": [redirect], "client_name": "x"}
    )
    assert response.status_code == 400


async def test_a_loopback_redirect_is_allowed_for_local_clients(
    anonymous: httpx.AsyncClient,
) -> None:
    for uri in ("http://localhost:33418/callback", "http://127.0.0.1:5000/cb"):
        response = await anonymous.post("/register", json={"redirect_uris": [uri]})
        assert response.status_code == 201, uri


async def test_unapproved_clients_expire_and_are_bounded(
    app: FastAPI, anonymous: httpx.AsyncClient, browser: httpx.AsyncClient
) -> None:
    approved = await connect(app, anonymous, browser)
    async with app.state.engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO oauth_clients (client_id, info) "
                "SELECT 'bulk-' || n, '{\"client_id\": \"x\"}' FROM generate_series(1, 50) n"
            )
        )
        await conn.execute(text("UPDATE oauth_clients SET created_at = now() - interval '2 days'"))

    # The full house is old, so registering sweeps it away and succeeds...
    await register(anonymous, name="Fresh")
    async with app.state.engine.connect() as conn:
        left = (await conn.execute(text("SELECT count(*) FROM oauth_clients"))).scalar()
    assert left == 2  # the approved client, which has a grant, and the fresh one

    # ...but fifty clients nobody has approved yet is the limit.
    async with app.state.engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO oauth_clients (client_id, info) "
                "SELECT 'new-' || n, '{\"client_id\": \"x\"}' FROM generate_series(1, 49) n"
            )
        )
    refused = await anonymous.post("/register", json={"redirect_uris": [REDIRECT]})
    assert refused.status_code == 400
    # The approved client keeps working throughout.
    bearer = approved["tokens"]["access_token"]
    assert (await rpc(anonymous, "tools/list", {}, bearer)).status_code == 200


# ---- Access control of the protocol endpoints ----


async def test_unknown_clients_and_bad_requests_get_errors_not_redirects(
    anonymous: httpx.AsyncClient,
) -> None:
    response = await anonymous.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": "nobody",
            "redirect_uri": REDIRECT,
            "code_challenge": "x" * 43,
            "code_challenge_method": "S256",
        },
    )
    assert response.status_code == 400  # never a redirect to an unregistered address

    info = await register(anonymous)
    plain = await anonymous.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": info["client_id"],
            "redirect_uri": REDIRECT,
            "code_challenge": "x" * 43,
            "code_challenge_method": "plain",
        },
    )
    assert "error" in plain.headers.get("location", plain.text)
