import httpx
from sqlalchemy import text

from second_brain.providers.fake import FakeEmbedder


async def _create(client: httpx.AsyncClient, **body: object) -> dict[str, object]:
    response = await client.post("/notes", json=body)
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


async def test_capture_needs_only_content(client: httpx.AsyncClient) -> None:
    note = await _create(client, content="call the plumber about the boiler")

    assert note["kind"] == "thought"
    assert note["title"] is None
    assert note["version"] == 1
    assert note["source"] == "capture"


async def test_kind_is_inferred(client: httpx.AsyncClient) -> None:
    long_text = "word " * 100
    cases = {
        "short, no heading": ("remember the milk", "thought"),
        "long, no heading": (long_text, "note"),
        "short with a heading": ("# Plan\nbuy milk", "note"),
        "a bare url": ("https://htmx.org/essays/", "link"),
        "a url and a comment": ("https://htmx.org/essays/ why Pantry has no React", "link"),
    }

    notes = {}
    for label, (content, expected) in cases.items():
        notes[label] = await _create(client, content=content)
        assert notes[label]["kind"] == expected, label

    link = notes["a url and a comment"]
    assert link["source_url"] == "https://htmx.org/essays/"
    assert link["content"] == "why Pantry has no React"


async def test_explicit_link_needs_a_url(client: httpx.AsyncClient) -> None:
    response = await client.post("/notes", json={"content": "no url here", "kind": "link"})

    assert response.status_code == 422


async def test_empty_content_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post("/notes", json={"content": "  \n "})

    assert response.status_code == 422


async def test_identical_recapture_returns_the_same_note(
    client: httpx.AsyncClient, embedder: FakeEmbedder
) -> None:
    first = await _create(client, content="same thought", tags=["a"])
    calls = len(embedder.calls)

    second = await client.post("/notes", json={"content": "same thought", "tags": ["a"]})

    assert second.status_code == 200
    assert second.json()["id"] == first["id"]
    assert len(embedder.calls) == calls, "a duplicate must not be embedded again"


async def test_same_content_outside_the_window_is_a_new_note(
    client: httpx.AsyncClient, app: object
) -> None:
    first = await _create(client, content="call mom")
    async with app.state.engine.begin() as conn:  # type: ignore[attr-defined]
        await conn.execute(text("UPDATE notes SET created_at = now() - interval '1 hour'"))

    second = await _create(client, content="call mom")

    assert second["id"] != first["id"]


async def test_provider_failure_stores_nothing(
    client: httpx.AsyncClient, embedder: FakeEmbedder, app: object
) -> None:
    embedder.fail = True

    response = await client.post("/notes", json={"content": "will not be stored"})

    assert response.status_code == 503
    async with app.state.engine.connect() as conn:  # type: ignore[attr-defined]
        assert (await conn.execute(text("SELECT count(*) FROM notes"))).scalar_one() == 0


async def test_edit_appends_a_version_and_reindexes(client: httpx.AsyncClient, app: object) -> None:
    note = await _create(client, content="# Plan\nfirst draft")

    response = await client.put(
        f"/notes/{note['id']}",
        json={"content": "# Plan\nsecond draft", "base_version": 1},
    )

    assert response.status_code == 200
    assert response.json()["version"] == 2
    async with app.state.engine.connect() as conn:  # type: ignore[attr-defined]
        rows = (await conn.execute(text("SELECT text FROM chunks"))).scalars().all()
    assert rows == ["second draft"]


async def test_edit_from_a_stale_version_is_refused(client: httpx.AsyncClient) -> None:
    note = await _create(client, content="v1")
    await client.put(f"/notes/{note['id']}", json={"content": "v2", "base_version": 1})

    response = await client.put(f"/notes/{note['id']}", json={"content": "mine", "base_version": 1})

    assert response.status_code == 409
    assert response.json()["current"]["content"] == "v2"


async def test_unchanged_edit_is_a_no_op(client: httpx.AsyncClient) -> None:
    note = await _create(client, content="stable")

    response = await client.put(
        f"/notes/{note['id']}", json={"content": "stable", "base_version": 1}
    )

    assert response.status_code == 200
    assert response.json()["version"] == 1


async def test_delete_hides_the_note_and_drops_its_chunks(
    client: httpx.AsyncClient, app: object
) -> None:
    note = await _create(client, content="to delete")

    assert (await client.delete(f"/notes/{note['id']}")).status_code == 204

    assert (await client.get(f"/notes/{note['id']}")).status_code == 404
    async with app.state.engine.connect() as conn:  # type: ignore[attr-defined]
        assert (await conn.execute(text("SELECT count(*) FROM chunks"))).scalar_one() == 0
        assert (await conn.execute(text("SELECT count(*) FROM notes"))).scalar_one() == 1


async def test_versions_list_newest_first_with_authors(client: httpx.AsyncClient) -> None:
    note = await _create(client, content="one")
    await client.put(f"/notes/{note['id']}", json={"content": "two", "base_version": 1})

    versions = (await client.get(f"/notes/{note['id']}/versions")).json()

    assert [v["version"] for v in versions] == [2, 1]
    assert [v["content"] for v in versions] == ["two", "one"]
    assert {v["author"] for v in versions} == {"owner"}


async def test_restore_brings_back_content_and_chunks_as_a_new_version(
    client: httpx.AsyncClient, app: object
) -> None:
    note = await _create(client, title="Plan", content="original text", tags=["x"])
    await client.put(
        f"/notes/{note['id']}",
        json={"title": "Plan", "content": "changed text", "tags": ["y"], "base_version": 1},
    )

    restored = await client.post(f"/notes/{note['id']}/restore", json={"version": 1})

    body = restored.json()
    assert restored.status_code == 200
    assert (body["content"], body["tags"], body["version"]) == ("original text", ["x"], 3)
    async with app.state.engine.connect() as conn:  # type: ignore[attr-defined]
        rows = (await conn.execute(text("SELECT text FROM chunks"))).scalars().all()
    assert rows == ["original text"]


async def test_restore_of_an_unknown_version_is_404(client: httpx.AsyncClient) -> None:
    note = await _create(client, content="one")

    response = await client.post(f"/notes/{note['id']}/restore", json={"version": 9})

    assert response.status_code == 404


async def test_upload_reads_frontmatter_and_title(client: httpx.AsyncClient) -> None:
    markdown = "---\ntags: [interview]\n---\n# Verdance prep\n\nask about on-call\n"

    response = await client.post(
        "/notes/upload",
        files={"file": ("prep.md", markdown, "text/markdown")},
        data={"tags": "career"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "Verdance prep"
    assert body["content"] == "ask about on-call"
    assert body["tags"] == ["interview", "career"]


async def test_chunks_have_both_indexes_populated(client: httpx.AsyncClient, app: object) -> None:
    await _create(client, title="Waypoint", content="# Risks\nrebalance during deploy")

    async with app.state.engine.connect() as conn:  # type: ignore[attr-defined]
        row = (
            await conn.execute(
                text(
                    "SELECT tsv::text, vector_dims(embedding), embedding_model, heading_path "
                    "FROM chunks"
                )
            )
        ).one()
    assert "'waypoint':1A" in row[0]
    assert "'risk':2B" in row[0]
    assert row[1:] == (1024, "fake-embed", "Risks")
