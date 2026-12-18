"""The browser side of OAuth for MCP clients, and the owner's list of grants.

`/oauth/consent` is where an MCP client sends the owner: log in if needed, then say what the
client may do. The pages are plain server-rendered HTML; step 9's web page restyles them. The
protocol endpoints themselves (`/authorize`, `/token`, `/register`, `/revoke` and the
metadata) come from the MCP SDK and are mounted in `main`.
"""

import uuid
from html import escape
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from second_brain.auth.deps import check_origin, require_session
from second_brain.auth.login import check_login
from second_brain.auth.oauth import ConsentRequest, OAuthService
from second_brain.auth.sessions import COOKIE_NAME, SessionService
from second_brain.auth.tokens import READ, WRITE
from second_brain.schemas.auth import GrantOut

router = APIRouter(prefix="/oauth", tags=["oauth"])
owner_only = [Depends(require_session)]

SCOPE_TEXT = {
    READ: "Search your notes, read them and ask questions of them",
    WRITE: "Add new notes",
}

# The consent page must not be framed (clickjacking would approve a grant), and it needs
# no script, no images and no other origin.
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "Referrer-Policy": "no-referrer",
}

STYLE = (
    "body{font:16px/1.5 system-ui,sans-serif;max-width:28rem;margin:3rem auto;padding:0 1rem}"
    "button{font:inherit;padding:.5rem 1rem;margin-right:.5rem}input[type=password]{font:inherit;"
    "padding:.5rem;width:100%;box-sizing:border-box;margin:.5rem 0 1rem}"
    "label{display:block;margin:.5rem 0}.error{color:#b00020}code{background:#eee;padding:0 .25rem}"
)


def _oauth(request: Request) -> OAuthService:
    service: OAuthService = request.app.state.oauth
    return service


def _page(body: str, *, status: int = 200, headers: dict[str, str] | None = None) -> HTMLResponse:
    html = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Second Brain</title><style>{STYLE}</style><body>{body}</body></html>"
    )
    return HTMLResponse(html, status_code=status, headers={**PAGE_HEADERS, **(headers or {})})


def _error_page(message: str, status: int = 400) -> HTMLResponse:
    return _page(f"<h1>Second Brain</h1><p class=error>{escape(message)}</p>", status=status)


async def _is_owner(request: Request) -> bool:
    cookie = request.cookies.get(COOKIE_NAME)
    sessions: SessionService = request.app.state.sessions
    return cookie is not None and await sessions.verify(cookie) is not None


def _login_page(signed: str, error: str | None = None, status: int = 200) -> HTMLResponse:
    problem = f"<p class=error>{escape(error)}</p>" if error else ""
    return _page(
        "<h1>Second Brain</h1><p>Log in to approve a connection.</p>"
        f"{problem}<form method=post action=/oauth/consent>"
        f'<input type=hidden name=request value="{escape(signed)}">'
        "<input type=hidden name=action value=login>"
        "<label>Password<input type=password name=password autocomplete=current-password "
        "required autofocus></label><button type=submit>Log in</button></form>",
        status=status,
    )


async def _consent_page(
    oauth: OAuthService, pending: ConsentRequest, signed: str, error: str | None = None
) -> HTMLResponse:
    name = await oauth.client_label(pending.client_id)
    returns_to = urlsplit(pending.redirect_uri).netloc
    boxes = "".join(
        f"<label><input type=checkbox name=scope value={escape(scope)} checked> "
        f"{escape(SCOPE_TEXT[scope])} <code>{escape(scope)}</code></label>"
        for scope in pending.scopes
    )
    problem = f"<p class=error>{escape(error)}</p>" if error else ""
    return _page(
        f"<h1>Connect an app?</h1><p><strong>{escape(name)}</strong> asks to use your second "
        "brain. The name is its own claim: check that you started this from the app you "
        f"expect. After you answer, you are sent back to <code>{escape(returns_to)}</code>.</p>"
        f"{problem}<form method=post action=/oauth/consent>"
        f'<input type=hidden name=request value="{escape(signed)}">'
        f"<p>Allow it to:</p>{boxes}"
        "<button type=submit name=action value=approve>Allow</button>"
        "<button type=submit name=action value=deny>Deny</button></form>",
    )


@router.get("/consent", include_in_schema=False)
async def consent(request: Request, signed: Annotated[str, Query(alias="request")]) -> Response:
    oauth = _oauth(request)
    pending = oauth.read_request(signed)
    if pending is None:
        return _error_page(
            "This approval link is invalid or has expired. Start again from the app."
        )
    if not await _is_owner(request):
        return _login_page(signed)
    return await _consent_page(oauth, pending, signed)


@router.post("/consent", include_in_schema=False)
async def answer(request: Request) -> Response:
    oauth = _oauth(request)
    form = await request.form()
    signed = str(form.get("request", ""))
    pending = oauth.read_request(signed)
    if pending is None:
        return _error_page(
            "This approval link is invalid or has expired. Start again from the app."
        )
    action = form.get("action")

    if action == "login":
        try:
            await check_login(request, str(form.get("password", "")))
        except HTTPException as exc:
            return _login_page(signed, str(exc.detail), exc.status_code)
        sessions: SessionService = request.app.state.sessions
        back = RedirectResponse(f"/oauth/consent?request={signed}", status_code=303)
        sessions.set_cookie(back, await sessions.issue())
        return back

    # Approving is a cookie-authenticated write, so it gets the same CSRF check as any other.
    try:
        check_origin(request, required=True)
    except HTTPException as exc:
        return _error_page(str(exc.detail), exc.status_code)
    if not await _is_owner(request):
        return _login_page(signed, "Your login expired. Log in again.", 401)
    if action == "deny":
        return RedirectResponse(oauth.deny(pending), status_code=303)
    if action != "approve":
        return _error_page("Unknown action")
    scopes = [str(s) for s in form.getlist("scope")]
    if not set(scopes) & set(pending.scopes):
        return await _consent_page(oauth, pending, signed, "Choose at least one permission.")
    return RedirectResponse(await oauth.approve(pending, scopes), status_code=303)


# ---- Grants: what the owner has approved ----


@router.get("/grants", response_model=list[GrantOut], dependencies=owner_only)
async def list_grants(request: Request) -> object:
    return await _oauth(request).list_grants()


@router.delete("/grants/{grant_id}", status_code=204, dependencies=owner_only)
async def revoke_grant(grant_id: uuid.UUID, request: Request) -> None:
    """Ends a grant: every token it issued stops working at once."""
    if not await _oauth(request).revoke_grant(grant_id):
        raise HTTPException(404, "No live grant with that id")
