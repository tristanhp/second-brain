"""The web page: a React app built by Vite from `frontend/` into `static/`.

`/` is one HTML document and `/static` holds its scripts, styles, fonts and icons. Both are
public, because they contain no notes: everything private is fetched from the API, which
checks the session. Views live in the URL's fragment (`/#/note/<id>`), so they never collide
with API paths.
"""

import secrets
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, PlainTextResponse
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

STATIC = Path(__file__).parent / "static"
NONCE_PLACEHOLDER = "__CSP_NONCE__"


def page_headers(nonce: str) -> dict[str, str]:
    """Note text is untrusted. The scripts only ever build elements and text, and this policy
    backs that up: no inline script, no inline style but the one the dialog adds (it carries
    the nonce), nothing from another origin, and (where the browser supports Trusted Types)
    `innerHTML` and its relatives throw. `data:` images are the paper grain."""
    return {
        "Cache-Control": "no-cache",
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'self'; style-src 'self' 'nonce-{nonce}'; "
            "font-src 'self'; img-src 'self' data:; connect-src 'self'; manifest-src 'self'; "
            "form-action 'self'; base-uri 'none'; frame-ancestors 'none'; "
            "require-trusted-types-for 'script'; trusted-types 'none'"
        ),
        "Referrer-Policy": "same-origin",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    }


class _Static(StaticFiles):
    """Vite names the files under `assets/` after their content, so they are kept for a year.
    The rest keep their names, so a browser must check for a newer one each time."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        hashed = path.startswith("assets/")
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if hashed else "no-cache"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response


def mount(app: FastAPI) -> None:
    @app.get("/", include_in_schema=False)
    async def page() -> Response:
        index = STATIC / "index.html"
        if not index.is_file():
            return PlainTextResponse(
                "The web page is not built: run `npm ci && npm run build` in frontend/.", 503
            )
        nonce = secrets.token_urlsafe(16)
        html = index.read_text().replace(NONCE_PLACEHOLDER, nonce)
        return HTMLResponse(html, headers=page_headers(nonce))

    # The API must start, and its tests run, without the page having been built.
    app.mount("/static", _Static(directory=STATIC, check_dir=False), name="static")
