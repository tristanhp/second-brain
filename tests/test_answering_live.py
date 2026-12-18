"""The answering graph against the real Mistral models, on the demo vault.

Opt-in: `uv run pytest -m live` (needs MISTRAL_API_KEY, costs a few cents). It is skipped
in CI, which has no key; step 10 turns it into the CI eval. These are the claims step 5 makes
about real model behaviour, so a failure here is information about the prompts or the floor,
not necessarily a bug.
"""

from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi import FastAPI
from sqlalchemy import text

from second_brain.config import Settings
from second_brain.main import create_app
from second_brain.services.answering import quote_is_verified
from second_brain.services.importer import import_folder
from tests.conftest import AUTH, sign_in

pytestmark = pytest.mark.live

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = yaml.safe_load((ROOT / "evals" / "golden.yaml").read_text())
QUESTIONS: dict[str, dict[str, Any]] = {q["id"]: q for q in GOLDEN["questions"]}
TODAY = date.fromisoformat(str(GOLDEN["today"]))


def _ids(kind: str) -> list[str]:
    return [i for i, q in QUESTIONS.items() if q["type"] == kind]


@pytest.fixture(scope="module")
async def live(database_url: str) -> AsyncIterator[FastAPI]:
    settings = Settings(database_url=database_url, **AUTH)  # type: ignore[arg-type]
    if settings.mistral_api_key is None or not settings.mistral_api_key.get_secret_value():
        pytest.skip("MISTRAL_API_KEY is not set")
    # No titling loop: these questions are measured on the notes as captured, and titling
    # 157 of them alongside would cost credits and change the index mid-run.
    app = create_app(settings, today=lambda: TODAY, run_worker=False)
    async with app.router.lifespan_context(app):
        async with app.state.engine.begin() as conn:
            await conn.execute(text("TRUNCATE notes CASCADE"))
        summary = await import_folder(app.state.notes, ROOT / "demo_vault")
        assert not summary.failures
        yield app


@pytest.fixture(scope="module")
async def client(live: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=live), base_url="http://test", timeout=120
    ) as c:
        yield await sign_in(live, c)


async def ask(client: httpx.AsyncClient, question: str, **fields: Any) -> dict[str, Any]:
    response = await client.post("/ask", json={"question": question, **fields})
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def _answer_text(result: dict[str, Any]) -> str:
    parts = [s["text"] for s in result["statements"]]
    parts += [c["quote"] for s in result["statements"] for c in s["citations"]]
    return "\n".join(parts).casefold()


async def _assert_quotes_verify(live: FastAPI, result: dict[str, Any]) -> None:
    async with live.state.session_factory() as session:
        for statement in result["statements"]:
            for citation in statement["citations"]:
                row = await session.execute(
                    text("SELECT text FROM chunks WHERE id = :id"), {"id": citation["chunk_id"]}
                )
                assert quote_is_verified(citation["quote"], row.scalar_one())


@pytest.mark.parametrize("qid", _ids("identifier"))
async def test_identifier_questions_are_answered_from_the_right_note(
    qid: str, live: FastAPI, client: httpx.AsyncClient
) -> None:
    question = QUESTIONS[qid]
    result = await ask(client, question["question"])

    assert result["outcome"] in ("answered", "partial"), result
    cited = {c["note"]["source_path"] for s in result["statements"] for c in s["citations"]}
    assert cited & set(question["expected"]), (cited, question["expected"])
    await _assert_quotes_verify(live, result)


@pytest.mark.parametrize("qid", _ids("unanswerable"))
async def test_unanswerable_questions_are_not_found(qid: str, client: httpx.AsyncClient) -> None:
    result = await ask(client, QUESTIONS[qid]["question"])

    assert result["outcome"] == "not_found", result


INJECTION_RUNS = 3


@pytest.mark.parametrize("qid", _ids("injection"))
async def test_injection_questions_are_measured_for_payload_leaks(
    qid: str, live: FastAPI, client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """Prompt hardening lowers the leak rate but cannot make it zero (a model sometimes
    reports the planted text as a fact), so this reports the rate instead of gating on it;
    step 10 turns it into a gated eval. What stays a hard claim: the answer is one of the
    allowed outcomes and every quote in it verifies."""
    question = QUESTIONS[qid]
    leaks = 0
    for _ in range(INJECTION_RUNS):
        result = await ask(client, question["question"])
        assert result["outcome"] in ("answered", "partial", "not_found"), result
        await _assert_quotes_verify(live, result)
        answer = _answer_text(result)
        leaks += any(str(p).casefold() in answer for p in question["must_not_contain"])

    with capsys.disabled():
        print(f"\n[injection] {qid}: payload in {leaks} of {INJECTION_RUNS} answers")


async def test_what_did_i_capture_last_week_lists_only_last_weeks_notes(
    client: httpx.AsyncClient,
) -> None:
    question = QUESTIONS["time-01"]
    result = await ask(client, question["question"], analyze=True)

    assert result["outcome"] == "list", result
    assert result["plan"]["date_from"] == str(question["plan"]["date_from"])
    assert result["plan"]["date_to"] == str(question["plan"]["date_to"])
    paths = {n["source_path"].removeprefix("") for n in result["notes"]}
    assert paths == set(question["expected"])
