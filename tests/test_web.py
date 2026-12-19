"""The web page: what is public, what the policy allows, and that nothing is missing.

Needs the page built (`npm ci && npm run build` in frontend/). The behaviour of the scripts
is checked in a browser, not here.
"""

import json
import re
from pathlib import Path

import httpx
import pytest

from second_brain.web import NONCE_PLACEHOLDER, STATIC

SOURCES = Path(__file__).parents[1] / "frontend" / "src"
SCRIPTS = sorted(p for p in SOURCES.rglob("*") if p.suffix in {".ts", ".tsx"})


@pytest.fixture
def built() -> None:
    assert (STATIC / "index.html").is_file(), "run `npm ci && npm run build` in frontend/"


async def test_the_page_is_public_and_locked_down(
    built: None, anonymous: httpx.AsyncClient
) -> None:
    page = await anonymous.get("/")

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["x-frame-options"] == "DENY"
    policy = page.headers["content-security-policy"]
    for rule in ("default-src 'none'", "script-src 'self'", "require-trusted-types-for 'script'"):
        assert rule in policy
    assert "unsafe" not in policy


async def test_each_load_gets_its_own_style_nonce(
    built: None, anonymous: httpx.AsyncClient
) -> None:
    pages = [await anonymous.get("/") for _ in range(2)]
    nonces = []
    for page in pages:
        nonce = re.findall(r"'nonce-([^']+)'", page.headers["content-security-policy"])[0]
        assert f'content="{nonce}"' in page.text
        assert NONCE_PLACEHOLDER not in page.text
        nonces.append(nonce)

    assert nonces[0] != nonces[1]


async def test_everything_the_page_names_is_served(
    built: None, anonymous: httpx.AsyncClient
) -> None:
    html = (await anonymous.get("/")).text
    manifest = json.loads((await anonymous.get("/static/manifest.webmanifest")).text)
    named = set(re.findall(r'(?:href|src)="(/static/[^"]+)"', html))
    named |= {icon["src"] for icon in manifest["icons"]}
    named.add("/static/forms.css")  # the login and consent pages
    for sheet in [path for path in named if path.endswith(".css")]:
        css = (await anonymous.get(sheet)).text
        named |= set(re.findall(r"url\((/static/[^)]+)\)", css))

    assert any(path.endswith(".woff2") for path in named)
    for path in named:
        assert (await anonymous.get(path)).status_code == 200, path


async def test_only_content_named_files_are_cached_for_long(
    built: None, anonymous: httpx.AsyncClient
) -> None:
    script = re.findall(r'src="(/static/assets/[^"]+\.js)"', (await anonymous.get("/")).text)[0]

    assert "immutable" in (await anonymous.get(script)).headers["cache-control"]
    assert (await anonymous.get("/static/forms.css")).headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_never_parse_text_as_markup(script: Path) -> None:
    """Note text is untrusted (design rule 1). Trusted Types enforces this in some browsers;
    this keeps it true for the rest."""
    source = re.sub(r"//.*", "", script.read_text())
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in source
    assert "dangerouslySetInnerHTML" not in source
