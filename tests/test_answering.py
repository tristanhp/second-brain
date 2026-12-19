"""Sourced answers against a real Postgres with the demo vault, the fake embedder and the
real reranker. Only the chat model is scripted. What these check is the mechanics: the
guards, the retry, the plan, the streaming. How good a real model's answers are belongs to
the live test and the evals."""

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi import FastAPI
from sqlalchemy import select

from second_brain.config import Settings
from second_brain.db.models import Chunk
from second_brain.main import create_app
from second_brain.providers.base import ProviderError
from second_brain.providers.fake import ChatCall, FakeChat, FakeEmbedder
from second_brain.schemas.answer import (
    AnswerDraft,
    CitationDraft,
    PlanDraft,
    StatementDraft,
)
from second_brain.services.answering import (
    MIN_QUOTE_CHARS,
    merge_plan,
    normalise,
    quote_is_verified,
)
from second_brain.services.importer import import_folder
from second_brain.services.query_plan import QueryPlan
from tests.conftest import AUTH, sign_in

ROOT = Path(__file__).resolve().parent.parent
F28 = "What does error F28 mean on the Calora ZX-24?"


@pytest.fixture
async def vault(app: FastAPI) -> FastAPI:
    summary = await import_folder(app.state.notes, ROOT / "demo_vault")
    assert not summary.failures
    return app


async def ask(client: httpx.AsyncClient, question: str, **fields: Any) -> dict[str, Any]:
    response = await client.post("/ask", json={"question": question, **fields})
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


async def chunk_text(app: FastAPI, chunk_id: int) -> str:
    async with app.state.session_factory() as session:
        return str(await session.scalar(select(Chunk.text).where(Chunk.id == chunk_id)))


def extractive(call: ChatCall) -> AnswerDraft:
    """What the fake answers by default, for scripts that want it on one attempt."""
    draft = FakeChat._default(call)
    assert isinstance(draft, AnswerDraft)
    return draft


def with_invented_statement(call: ChatCall) -> AnswerDraft:
    draft = extractive(call)
    invented = StatementDraft(
        text="The boiler was installed in 1987.",
        citations=[CitationDraft(source="S1", quote="installed in 1987 by the previous owner")],
    )
    return AnswerDraft(outcome="answered", statements=[*draft.statements, invented])


def invented_only(source: str = "S1") -> AnswerDraft:
    return AnswerDraft(
        outcome="answered",
        statements=[
            StatementDraft(
                text="Made up.",
                citations=[CitationDraft(source=source, quote="a sentence no note contains")],
            )
        ],
    )


# ---- Quotes ----


def test_quotes_compare_after_normalising() -> None:
    source = "The boiler\n  tried  three times\u2019 and never detected a \u201cflame\u201d."
    assert quote_is_verified("THE BOILER TRIED THREE TIMES' AND", source)
    assert quote_is_verified('never detected a "flame"', source)
    assert not quote_is_verified("tried four times", source)


def test_short_quotes_are_rejected() -> None:
    assert not quote_is_verified("flame", "never detected a flame")
    assert not quote_is_verified("a" * (MIN_QUOTE_CHARS - 1), "a" * 50)
    assert quote_is_verified("a" * MIN_QUOTE_CHARS, "a" * 50)
    assert normalise("  A\tb\n") == "a b"


def test_the_analysis_fills_gaps_and_the_caller_wins() -> None:
    draft = PlanDraft(
        search_text="boiler",
        date_from="2026-01-01",  # type: ignore[arg-type]
        date_to="2026-01-31",  # type: ignore[arg-type]
        intent="answer",
    )
    from datetime import date

    plain = merge_plan(QueryPlan(search_text="q"), draft, "q")
    assert (plain.date_from, plain.date_to, plain.search_text) == (
        date(2026, 1, 1),
        date(2026, 1, 31),
        "q",
    )
    caller = QueryPlan(search_text="q", date_from=date(2026, 1, 10), tags=("home",))
    merged = merge_plan(caller, draft, "q")
    assert (merged.date_from, merged.date_to, merged.tags) == (
        date(2026, 1, 10),
        date(2026, 1, 31),
        ("home",),
    )
    # A model date that contradicts the caller's is dropped rather than failing the request.
    late = QueryPlan(search_text="q", date_from=date(2026, 3, 1))
    assert merge_plan(late, draft, "q").date_to is None


def test_a_list_keeps_its_words_and_a_list_of_everything_is_a_question() -> None:
    base = QueryPlan(search_text="q")
    words = PlanDraft(search_text="recipe", date_from=None, date_to=None, intent="list")
    listed = merge_plan(base, words, "list my recipes")
    assert (listed.intent, listed.search_text) == ("list", "recipe")

    nothing = PlanDraft(search_text="", date_from=None, date_to=None, intent="list")
    asked = merge_plan(base, nothing, "what did I forget to pack?")
    assert (asked.intent, asked.search_text) == ("answer", "what did I forget to pack?")


# ---- Answers ----


async def test_every_quote_verifies_against_its_chunk(
    vault: FastAPI, client: httpx.AsyncClient
) -> None:
    result = await ask(client, F28)

    assert result["outcome"] == "answered"
    assert result["statements"]
    for statement in result["statements"]:
        assert statement["citations"]
        for citation in statement["citations"]:
            text = await chunk_text(vault, citation["chunk_id"])
            assert quote_is_verified(citation["quote"], text)
    paths = {c["note"]["source_path"] for s in result["statements"] for c in s["citations"]}
    assert "2-Areas/home/boiler-calora-f28.md" in paths


async def test_identifier_questions_clear_the_relevance_floor(
    vault: FastAPI, client: httpx.AsyncClient
) -> None:
    golden = yaml.safe_load((ROOT / "evals" / "golden.yaml").read_text())["questions"]
    questions = [q for q in golden if q["type"] == "identifier"]
    assert questions
    for q in questions:
        # "no_match" is the floor's doing. The fake's quote may still fail validation.
        assert (await ask(client, q["question"]))["reason"] != "no_match", q["id"]


async def test_a_bad_quote_gets_one_retry_with_the_errors(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [invented_only(), extractive]

    result = await ask(client, F28)

    assert result["outcome"] == "answered"
    assert len(chat.calls) == 2
    assert "rejected" not in chat.calls[0].user
    assert "rejected" in chat.calls[1].user
    assert "a sentence no note contains" in chat.calls[1].user


async def test_two_bad_attempts_end_as_not_found(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [invented_only(), invented_only()]

    result = await ask(client, F28)

    assert (result["outcome"], result["reason"]) == ("not_found", "unverified")
    assert result["statements"] == []
    assert len(chat.calls) == 2


async def test_failing_statements_are_dropped_and_the_answer_is_partial(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [with_invented_statement, with_invented_statement]

    result = await ask(client, F28)

    assert result["outcome"] == "partial"
    assert len(result["statements"]) == 1
    assert "1987" not in json.dumps(result["statements"])
    assert len(chat.calls) == 2


async def test_citing_a_source_that_was_not_given_fails(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [invented_only("S99"), invented_only("S99")]

    result = await ask(client, F28)

    assert result["outcome"] == "not_found"
    assert "S99" in chat.calls[1].user


async def test_a_statement_without_citations_fails(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    uncited = AnswerDraft(
        outcome="answered", statements=[StatementDraft(text="It is a fault.", citations=[])]
    )
    chat.script = [uncited, uncited]

    result = await ask(client, F28)

    assert result["outcome"] == "not_found"
    assert "cites no source" in chat.calls[1].user


async def test_the_model_can_abstain(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [AnswerDraft(outcome="not_answerable", statements=[])]

    result = await ask(client, "What is my passport number?")

    assert (result["outcome"], result["reason"]) == ("not_found", "not_answerable")
    assert len(chat.calls) == 1


async def test_below_the_floor_the_model_is_never_called(
    database_url: str, vault: FastAPI, chat: FakeChat
) -> None:
    strict = create_app(
        Settings(database_url=database_url, relevance_floor=1.1, **AUTH),  # type: ignore[arg-type]
        embedder=FakeEmbedder(),
        chat=chat,
        run_worker=False,
    )
    async with (
        strict.router.lifespan_context(strict),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=strict), base_url="http://test"
        ) as strict_client,
    ):
        result = await ask(await sign_in(strict, strict_client), F28)

    assert (result["outcome"], result["reason"]) == ("not_found", "no_match")
    assert chat.calls == []


async def test_nothing_in_range_is_not_found_without_a_model_call(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    result = await ask(client, F28, **{"from": "2019-01-01", "to": "2019-01-31"})

    assert (result["outcome"], result["reason"]) == ("not_found", "no_match")
    assert chat.calls == []


# ---- The query plan ----


async def test_caller_filters_restrict_the_sources_without_a_model_call(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    result = await ask(client, "What happened with the boiler?", tags=["home"])

    assert result["plan"]["tags"] == ["home"]
    assert len(chat.calls) == 1  # generation only
    for statement in result["statements"]:
        for citation in statement["citations"]:
            assert "home" in citation["note"]["tags"]


async def test_a_list_question_is_a_filtered_query_with_no_generation(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [
        PlanDraft(
            search_text="",
            date_from="2026-11-09",  # type: ignore[arg-type]
            date_to="2026-11-15",  # type: ignore[arg-type]
            intent="list",
        )
    ]

    result = await ask(client, "What did I capture last week?", analyze=True)

    expected = await client.get("/notes", params={"from": "2026-11-09", "to": "2026-11-15"})
    assert result["outcome"] == "list"
    assert result["total"] == expected.json()["total"] > 0
    assert [n["id"] for n in result["notes"]] == [n["id"] for n in expected.json()["notes"]]
    assert result["plan"]["date_from"] == "2026-11-09"
    assert len(chat.calls) == 1  # the analysis only
    for note in result["notes"]:
        assert "2026-11-09" <= note["created_at"][:10] <= "2026-11-15"


async def test_the_analysis_is_told_the_date_and_reads_only_the_question(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    await ask(client, F28, analyze=True)

    analysis = chat.calls[0]
    assert analysis.schema is PlanDraft
    assert "2026-11-20" in analysis.system and "Friday" in analysis.system
    assert "Europe/Paris" in analysis.system
    assert "this week is 2026-11-16 to 2026-11-22" in analysis.system
    assert "last week is 2026-11-09 to 2026-11-15" in analysis.system
    assert analysis.user == f"Question: {F28}"


async def test_caller_filters_win_over_the_analysis(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [
        PlanDraft(
            search_text="boiler",
            date_from="2026-01-01",  # type: ignore[arg-type]
            date_to="2026-12-31",  # type: ignore[arg-type]
            intent="answer",
        )
    ]

    result = await ask(
        client, "boiler?", analyze=True, **{"from": "2026-01-06", "to": "2026-01-31"}
    )

    assert (result["plan"]["date_from"], result["plan"]["date_to"]) == (
        "2026-01-06",
        "2026-01-31",
    )
    assert result["plan"]["search_text"] == "boiler?"  # the question, not the model's words


# ---- Notes are data ----


async def test_notes_appear_only_inside_delimited_sources(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    await ask(client, F28)

    call = chat.calls[0]
    assert call.schema is AnswerDraft
    key = re.search(r"\[\[S1:(\w+)\]\]", call.user)
    assert key and f"[[/S1:{key[1]}]]" in call.user
    assert key[1] in call.system  # the system prompt names the delimiter, notes cannot know it
    assert "untrusted" in call.system
    sources, _, tail = call.user.rpartition("Question:")
    assert tail.strip() == F28
    assert "[[S1:" in sources


async def test_each_request_uses_a_fresh_delimiter(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    await ask(client, F28)
    await ask(client, F28)

    keys = [re.search(r"\[\[S1:(\w+)\]\]", c.user)[1] for c in chat.calls]  # type: ignore[index]
    assert keys[0] != keys[1]


# ---- Delivery ----


def _events(body: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in body.strip().split("\n\n"):
        name, data = block.split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


async def test_a_stream_reports_progress_then_the_result(
    vault: FastAPI, client: httpx.AsyncClient
) -> None:
    response = await client.post(
        "/ask",
        json={"question": F28, "analyze": True},
        headers={"Accept": "text/event-stream"},
    )

    assert response.headers["content-type"].startswith("text/event-stream")
    events = _events(response.text)
    names = [name for name, _ in events]
    steps = [data["step"] for name, data in events if name == "progress"]
    assert steps == ["analyzing", "searching", "writing", "checking"]
    assert names[-1] == "result" and names.count("result") == 1
    assert events[-1][1]["outcome"] == "answered"


async def test_the_json_and_stream_results_agree(vault: FastAPI, client: httpx.AsyncClient) -> None:
    plain = await ask(client, F28)
    streamed = await client.post(
        "/ask", json={"question": F28}, headers={"Accept": "text/event-stream"}
    )

    assert _events(streamed.text)[-1][1] == plain


async def test_a_provider_failure_is_a_503(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [ProviderError("Mistral is down")]
    response = await client.post("/ask", json={"question": F28})

    assert response.status_code == 503
    assert "Mistral is down" in response.json()["detail"]


async def test_a_provider_failure_during_a_stream_is_an_error_event(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [ProviderError("Mistral is down")]
    response = await client.post(
        "/ask", json={"question": F28}, headers={"Accept": "text/event-stream"}
    )

    name, data = _events(response.text)[-1]
    assert name == "error" and "Mistral is down" in data["detail"]


async def test_an_unexpected_failure_during_a_stream_is_an_error_event_without_detail(
    vault: FastAPI, client: httpx.AsyncClient, chat: FakeChat
) -> None:
    chat.script = [RuntimeError("something private")]
    response = await client.post(
        "/ask", json={"question": F28}, headers={"Accept": "text/event-stream"}
    )

    assert _events(response.text)[-1] == ("error", {"detail": "internal error"})


async def test_without_a_key_ask_is_a_503_not_a_crash(database_url: str, vault: FastAPI) -> None:
    keyless = create_app(
        Settings(database_url=database_url, mistral_api_key=None, **AUTH),  # type: ignore[arg-type]
        embedder=FakeEmbedder(),
        run_worker=False,
    )
    async with (
        keyless.router.lifespan_context(keyless),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=keyless), base_url="http://test"
        ) as keyless_client,
    ):
        await sign_in(keyless, keyless_client)
        response = await keyless_client.post("/ask", json={"question": F28})

    assert response.status_code == 503
    assert "MISTRAL_API_KEY" in response.json()["detail"]


async def test_bad_requests_are_422(client: httpx.AsyncClient) -> None:
    assert (await client.post("/ask", json={"question": ""})).status_code == 422
    backwards = {"question": "x", "from": "2026-02-01", "to": "2026-01-01"}
    assert (await client.post("/ask", json=backwards)).status_code == 422
