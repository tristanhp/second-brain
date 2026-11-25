"""Retrieval against a real Postgres with the demo vault, the fake embedder and the real
reranker. The fake embedder knows shared words but no synonyms, so these tests check the
mechanics; how good the ranking is belongs to the evals (step 10)."""

from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import pytest
import yaml
from fastapi import FastAPI
from sqlalchemy import text

from second_brain.services.importer import import_folder
from second_brain.services.query_plan import QueryPlan
from second_brain.services.retrieval import (
    PER_NOTE_CAP,
    VECTOR_UNFILTERED_SQL,
    Mode,
    Scored,
    cap_per_note,
    fuse,
    vector_filtered_sql,
)

VAULT = Path(__file__).resolve().parent.parent / "demo_vault"
PARIS = ZoneInfo("Europe/Paris")
MODES = list(Mode)


@pytest.fixture
async def vault(app: FastAPI) -> FastAPI:
    summary = await import_folder(app.state.notes, VAULT)
    assert not summary.failures
    return app


async def _search(client: httpx.AsyncClient, **params: Any) -> list[dict[str, Any]]:
    response = await client.get("/search", params=params)
    assert response.status_code == 200, response.text
    return response.json()["hits"]  # type: ignore[no-any-return]


async def test_every_mode_returns_ranked_results(vault: FastAPI, client: httpx.AsyncClient) -> None:
    for mode in MODES:
        hits = await _search(client, q="What does error F28 mean on the boiler?", mode=mode)

        assert 0 < len(hits) <= 8, mode
        paths = [h["note"]["source_path"] for h in hits]
        assert "2-Areas/home/boiler-calora-f28.md" in paths, mode
        assert max(Counter(h["note"]["id"] for h in hits).values()) <= PER_NOTE_CAP

        scores = [h["scores"] for h in hits]
        if mode is Mode.FTS:
            values = [s["fts_rank"] for s in scores]
            assert values == sorted(values, reverse=True)
            assert all(s["vector_distance"] is None for s in scores)
        elif mode is Mode.VECTOR:
            values = [s["vector_distance"] for s in scores]
            assert values == sorted(values)
            assert all(s["fts_rank"] is None for s in scores)
        elif mode is Mode.HYBRID:
            values = [s["fused_score"] for s in scores]
            assert values == sorted(values, reverse=True)
            assert all(s["rerank_score"] is None for s in scores)
        else:
            values = [s["rerank_score"] for s in scores]
            assert values == sorted(values, reverse=True)
            assert paths[0] == "2-Areas/home/boiler-calora-f28.md"


async def test_a_date_filter_excludes_notes_outside_the_range_in_every_mode(
    vault: FastAPI, client: httpx.AsyncClient
) -> None:
    start, end = date(2026, 11, 9), date(2026, 11, 15)

    for mode in MODES:
        hits = await _search(
            client, q="notes about work and home", mode=mode, **{"from": start, "to": end}
        )

        assert hits, mode
        for hit in hits:
            days = [_local_day(hit["note"][key]) for key in ("created_at", "updated_at")]
            assert any(start <= day <= end for day in days), (mode, hit["note"]["source_path"])


def _local_day(value: str) -> date:
    return datetime.fromisoformat(value).astimezone(PARIS).date()


async def test_a_filter_matching_few_chunks_still_returns_all_of_them(
    vault: FastAPI, client: httpx.AsyncClient
) -> None:
    async with vault.state.engine.begin() as conn:
        note_id = await conn.scalar(
            text("SELECT id FROM notes WHERE source_path = '2-Areas/cooking/lemon-tart.md'")
        )
        await conn.execute(
            text("UPDATE notes SET tags = ARRAY['only-one'] WHERE id = :id"), {"id": note_id}
        )
        expected = await conn.scalar(
            text("SELECT count(*) FROM chunks WHERE note_id = :id"), {"id": note_id}
        )

    # A question about something else entirely: its nearest chunks are all filtered out.
    hits = await _search(client, q="Kafka consumer rebalance", mode="vector", tags="only-one")

    assert len(hits) == min(expected, PER_NOTE_CAP)
    assert {h["note"]["id"] for h in hits} == {str(note_id)}


async def test_unfiltered_vector_search_can_use_the_index_and_filtered_does_not(
    vault: FastAPI,
) -> None:
    embedding = str([1.0] + [0.0] * 1023)
    params = {"embedding": embedding, "limit": 50}

    async with vault.state.engine.connect() as conn:
        # The vault is small enough for the planner to prefer a sequential scan.
        await conn.execute(text("SET LOCAL enable_seqscan = off"))
        unfiltered = await conn.execute(text("EXPLAIN " + VECTOR_UNFILTERED_SQL), params)
        filtered = await conn.execute(
            text("EXPLAIN " + vector_filtered_sql("notes.deleted_at IS NULL")), params
        )
        assert "chunks_embedding_idx" in "\n".join(r[0] for r in unfiltered)
        assert "chunks_embedding_idx" not in "\n".join(r[0] for r in filtered)


async def test_unfiltered_vector_search_returns_more_than_the_index_default(
    vault: FastAPI,
) -> None:
    service = vault.state.search

    async with service._sessions() as session:
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        found = await service._vector(
            session, QueryPlan(search_text="boiler"), [1.0] + [0.0] * 1023
        )

    assert len(found) == 50, "hnsw.ef_search must be raised above its default of 40"


async def test_dates_are_whole_days_in_the_owners_time_zone(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    for moment, label in (
        ("2026-03-09T23:59:00+01:00", "before"),
        ("2026-03-10T00:00:00+01:00", "first minute"),
        ("2026-03-10T23:59:00+01:00", "last minute"),
        ("2026-03-11T00:00:00+01:00", "after"),
    ):
        note = (await client.post("/notes", json={"content": f"boiler {label}"})).json()
        async with app.state.engine.begin() as conn:
            await conn.execute(
                text("UPDATE notes SET created_at = :at, updated_at = :at WHERE id = :id"),
                {"at": datetime.fromisoformat(moment), "id": note["id"]},
            )

    day = {"from": "2026-03-10", "to": "2026-03-10"}
    hits = await _search(client, q="boiler", mode="fts", **day)

    assert sorted(h["text"] for h in hits) == ["boiler first minute", "boiler last minute"]


async def test_deleted_notes_are_not_found(client: httpx.AsyncClient) -> None:
    note = (await client.post("/notes", json={"content": "zanzibar spice order"})).json()
    await client.delete(f"/notes/{note['id']}")

    for mode in MODES:
        assert await _search(client, q="zanzibar", mode=mode) == []
    assert (await client.get("/notes")).json()["total"] == 0


@pytest.mark.parametrize(
    "question",
    ["the and of", "!!!", "' | & ( ) <-> :*", "back\\slash \\' quote", "nul\x00byte"],
)
async def test_any_question_text_is_safe(client: httpx.AsyncClient, question: str) -> None:
    await client.post("/notes", json={"content": "an ordinary thought"})

    for mode in MODES:
        await _search(client, q=question, mode=mode)


async def test_search_needs_text_and_ordered_dates(client: httpx.AsyncClient) -> None:
    assert (await client.get("/search")).status_code == 422
    assert (await client.get("/search", params={"q": "  "})).status_code == 422
    backwards = {"q": "x", "from": "2026-02-01", "to": "2026-01-01"}
    assert (await client.get("/search", params=backwards)).status_code == 422
    assert (await client.get("/search", params={"q": "x", "k": 0})).status_code == 422


async def test_an_unencoded_plus_in_the_mode_is_accepted(client: httpx.AsyncClient) -> None:
    response = await client.get("/search?q=x&mode=hybrid+rerank")

    assert response.status_code == 200
    assert response.json()["mode"] == "hybrid+rerank"


async def test_a_provider_failure_is_a_503_but_full_text_still_works(
    client: httpx.AsyncClient, embedder: Any
) -> None:
    await client.post("/notes", json={"content": "boiler pressure"})
    embedder.fail = True

    response = await client.get("/search", params={"q": "boiler"})

    assert response.status_code == 503
    assert "nothing was stored" not in response.text
    assert await _search(client, q="boiler", mode="fts")


async def test_list_returns_every_match_newest_first_with_a_total(
    vault: FastAPI, client: httpx.AsyncClient
) -> None:
    window = {"from": "2026-11-09", "to": "2026-11-15"}

    first = (await client.get("/notes", params={**window, "limit": 5})).json()
    second = (await client.get("/notes", params={**window, "limit": 5, "offset": 5})).json()

    assert first["total"] > 5
    assert len(first["notes"]) == 5
    created = [n["created_at"] for n in first["notes"] + second["notes"]]
    parsed = [datetime.fromisoformat(c) for c in created]
    assert parsed == sorted(parsed, reverse=True)
    assert not {n["id"] for n in first["notes"]} & {n["id"] for n in second["notes"]}


async def test_list_matches_the_golden_list_questions(
    vault: FastAPI, client: httpx.AsyncClient
) -> None:
    golden = yaml.safe_load((VAULT.parent / "evals" / "golden.yaml").read_text())
    checked = 0
    for question in golden["questions"]:
        plan = question.get("plan")
        exact = question["type"] == "list" or question.get("exhaustive")
        if not plan or not exact or "search_text" in plan:
            continue
        params = {"limit": 200, "tags": plan.get("tags", [])}
        if "date_from" in plan:
            params |= {"from": plan["date_from"], "to": plan["date_to"]}

        page = (await client.get("/notes", params=params)).json()

        assert {n["source_path"] for n in page["notes"]} == set(question["expected"])
        checked += 1
    assert checked >= 3


async def test_list_search_text_is_a_full_text_condition(client: httpx.AsyncClient) -> None:
    await client.post("/notes", json={"content": "the boiler is leaking", "tags": ["Home"]})
    await client.post("/notes", json={"content": "buy lemons", "tags": ["home"]})

    page = (await client.get("/notes", params={"q": "boilers", "tags": "HOME"})).json()

    assert page["total"] == 1
    assert page["notes"][0]["content"] == "the boiler is leaking"


def _scored(chunk_id: int, note: int) -> Scored:
    return Scored(chunk_id, UUID(int=note))


def test_fusion_adds_reciprocal_ranks() -> None:
    fused = fuse([_scored(1, 1), _scored(2, 2)], [_scored(2, 2), _scored(3, 3)])

    assert [s.chunk_id for s in fused] == [2, 1, 3]
    assert fused[0].fused_score == pytest.approx(1 / 62 + 1 / 61)


def test_the_per_note_cap_skips_extra_chunks_and_fills_from_below() -> None:
    ranked = [_scored(i, 1) for i in range(5)] + [_scored(10, 2)]

    assert [s.chunk_id for s in cap_per_note(ranked, 4)] == [0, 1, 2, 10]
