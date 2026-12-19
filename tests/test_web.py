"""The web page: what is public, what the policy allows, and that nothing is missing.

The behaviour of the scripts is checked in a browser, not here.
"""

import json
import re

import httpx
import pytest

from second_brain.web import STATIC

SCRIPTS = sorted((STATIC / "js").glob("*.js"))


async def test_the_page_is_public_and_locked_down(anonymous: httpx.AsyncClient) -> None:
    page = await anonymous.get("/")

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["x-frame-options"] == "DENY"
    policy = page.headers["content-security-policy"]
    for rule in ("default-src 'none'", "script-src 'self'", "require-trusted-types-for 'script'"):
        assert rule in policy
    assert "unsafe" not in policy


async def test_everything_the_page_names_is_served(anonymous: httpx.AsyncClient) -> None:
    html = (await anonymous.get("/")).text
    manifest = json.loads((await anonymous.get("/static/manifest.webmanifest")).text)
    css = (await anonymous.get("/static/app.css")).text
    named = set(re.findall(r'(?:href|src)="(/static/[^"]+)"', html))
    named |= {icon["src"] for icon in manifest["icons"]}
    named |= {f"/static/{font}" for font in re.findall(r'url\("(fonts/[^"]+)"\)', css)}
    for script in SCRIPTS:
        named |= {f"/static/js/{m}" for m in re.findall(r'from "\./([^"]+)"', script.read_text())}

    assert named
    for path in named:
        assert (await anonymous.get(path)).status_code == 200, path


async def test_scripts_and_styles_are_checked_for_newer_versions(
    anonymous: httpx.AsyncClient,
) -> None:
    script = await anonymous.get("/static/js/app.js")
    font = await anonymous.get("/static/fonts/gentium-400.woff2")

    assert script.headers["content-type"].startswith("text/javascript")
    assert script.headers["cache-control"] == "no-cache"
    assert "max-age" in font.headers["cache-control"]


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_never_parse_text_as_markup(script: object) -> None:
    """Note text is untrusted (design rule 1). Trusted Types enforces this in some browsers;
    this keeps it true for the rest."""
    source = script.read_text()  # type: ignore[attr-defined]
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in re.sub(r"//.*", "", source)


def test_the_page_has_no_inline_script_or_style() -> None:
    html = (STATIC / "index.html").read_text()

    assert "<style" not in html and " style=" not in html
    assert all("src=" in tag for tag in re.findall(r"<script[^>]*>", html))
