"""The web page: static files served as they are, with no build step.

`/` is one HTML document and `/static` holds its stylesheet, scripts, fonts and icons. Both
are public, because they contain no notes: everything private is fetched from the API, which
checks the session. Views live in the URL's fragment (`/#/note/<id>`), so they never collide
with API paths.
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

STATIC = Path(__file__).parent / "static"

# Note text is untrusted. The scripts only ever build elements and text, and this policy backs
# that up: no inline script or style, nothing from another origin, and (where the browser
# supports Trusted Types) `innerHTML` and its relatives throw.
PAGE_HEADERS = {
    "Cache-Control": "no-cache",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
        "img-src 'self'; connect-src 'self'; manifest-src 'self'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'; require-trusted-types-for 'script'; "
        "trusted-types 'none'"
    ),
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


class _Static(StaticFiles):
    """File names carry no version, so a browser must check for a newer file each time (a 304
    costs little). Fonts never change under the same name and are kept for a year."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        is_font = path.endswith(".woff2")
        response.headers["Cache-Control"] = "public, max-age=31536000" if is_font else "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response


def mount(app: FastAPI) -> None:
    @app.get("/", include_in_schema=False)
    async def page() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers=PAGE_HEADERS)

    app.mount("/static", _Static(directory=STATIC), name="static")
