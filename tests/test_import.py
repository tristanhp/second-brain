from pathlib import Path

import httpx
import pytest
import yaml
from fastapi import FastAPI
from sqlalchemy import text

from second_brain.config import get_settings
from second_brain.services.importer import import_folder, parse_markdown
from second_brain.services.notes import ImportStatus, NoteService

ROOT = Path(__file__).resolve().parent.parent
VAULT = ROOT / "demo_vault"
GOLDEN = yaml.safe_load((ROOT / "evals" / "golden.yaml").read_text(encoding="utf-8"))


def _service(app: FastAPI) -> NoteService:
    service: NoteService = app.state.notes
    return service


async def _scalar(app: FastAPI, sql: str) -> object:
    async with app.state.engine.connect() as conn:
        return (await conn.execute(text(sql))).scalar_one()


def test_parse_reads_frontmatter_title_and_body() -> None:
    parsed = parse_markdown(
        "---\ncreated: 2026-10-14T18:20:00+02:00\ntags: [job-search]\nkind: note\n---\n"
        "# Title\n\nBody.\n"
    )

    assert parsed.draft.title == "Title"
    assert parsed.draft.content.strip() == "Body."
    assert parsed.draft.tags == ["job-search"]
    assert parsed.created_at is not None
    assert parsed.created_at.utcoffset() is not None


def test_parse_accepts_a_file_with_no_frontmatter() -> None:
    parsed = parse_markdown("just some text")

    assert parsed.draft.content == "just some text"
    assert parsed.draft.title is None
    assert parsed.created_at is None


async def test_import_demo_vault_indexes_every_chunk(app: FastAPI) -> None:
    summary = await import_folder(_service(app), VAULT)

    files = len(list(VAULT.rglob("*.md")))
    assert not summary.failures
    assert summary.counts == {ImportStatus.CREATED: files}
    assert await _scalar(app, "SELECT count(*) FROM notes") == files
    assert await _scalar(app, "SELECT count(*) FROM chunks WHERE tsv = ''::tsvector") == 0
    assert await _scalar(app, "SELECT count(*) FROM chunks WHERE embedding IS NULL") == 0
    assert await _scalar(app, "SELECT min(vector_dims(embedding)) FROM chunks") == 1024
    # Every note has at least one chunk.
    orphans = (
        "SELECT count(*) FROM notes n "
        "WHERE NOT EXISTS (SELECT 1 FROM chunks c WHERE c.note_id = n.id)"
    )
    assert await _scalar(app, orphans) == 0


async def test_golden_set_paths_are_all_imported(app: FastAPI) -> None:
    await import_folder(_service(app), VAULT)
    wanted = {path for q in GOLDEN["questions"] for path in q.get("expected", [])}

    async with app.state.engine.connect() as conn:
        stored = set((await conn.execute(text("SELECT source_path FROM notes"))).scalars())

    assert wanted <= stored


async def test_import_keeps_dates_kind_and_title_from_the_file(app: FastAPI) -> None:
    await import_folder(_service(app), VAULT)

    async with app.state.engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT kind, source_url, created_at AT TIME ZONE 'Europe/Paris', title "
                    "FROM notes WHERE source_path = '0-Inbox/2026-05-06-2230.md'"
                )
            )
        ).one()
    assert row[0] == "link"
    assert row[1] == "https://www.postgresql.org/docs/current/explicit-locking.html"
    assert str(row[2]) == "2026-05-06 22:30:00"
    assert row[3] is None


async def test_reimport_is_a_no_op_until_a_file_changes(app: FastAPI, tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("# A\n\nfirst version", encoding="utf-8")
    service = _service(app)

    first = await import_folder(service, tmp_path)
    again = await import_folder(service, tmp_path)
    (tmp_path / "a.md").write_text("# A\n\nsecond version", encoding="utf-8")
    changed = await import_folder(service, tmp_path)

    assert first.counts == {ImportStatus.CREATED: 1}
    assert again.counts == {ImportStatus.UNCHANGED: 1}
    assert changed.counts == {ImportStatus.UPDATED: 1}
    assert await _scalar(app, "SELECT count(*) FROM notes") == 1
    assert await _scalar(app, "SELECT version FROM notes") == 2
    assert await _scalar(app, "SELECT count(*) FROM note_versions WHERE author = 'import'") == 2


async def test_reimport_never_resurrects_a_deleted_note_or_drops_a_missing_file(
    app: FastAPI, client: httpx.AsyncClient, tmp_path: Path
) -> None:
    (tmp_path / "keep.md").write_text("keep me", encoding="utf-8")
    (tmp_path / "gone.md").write_text("file will vanish", encoding="utf-8")
    (tmp_path / "deleted.md").write_text("deleted in the app", encoding="utf-8")
    await import_folder(_service(app), tmp_path)
    deleted_id = await _scalar(app, "SELECT id FROM notes WHERE source_path = 'deleted.md'")
    await client.delete(f"/notes/{deleted_id}")
    (tmp_path / "gone.md").unlink()

    summary = await import_folder(_service(app), tmp_path)

    assert summary.counts == {ImportStatus.UNCHANGED: 1, ImportStatus.SKIPPED_DELETED: 1}
    assert await _scalar(app, "SELECT count(*) FROM notes WHERE deleted_at IS NULL") == 2


async def test_a_bad_file_is_reported_without_stopping_the_import(
    app: FastAPI, tmp_path: Path
) -> None:
    (tmp_path / "bad.md").write_text("---\ntags: [unclosed\n---\nbody", encoding="utf-8")
    (tmp_path / "good.md").write_text("fine", encoding="utf-8")

    summary = await import_folder(_service(app), tmp_path)

    assert [path for path, _ in summary.failures] == ["bad.md"]
    assert summary.counts == {ImportStatus.CREATED: 1}


async def test_edit_then_restore_returns_the_original_content_and_search_results(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    await import_folder(_service(app), VAULT)
    path = "1-Projects/halvard-waypoint/inc-2291-postmortem.md"
    async with app.state.engine.connect() as conn:
        note_id = (
            await conn.execute(text("SELECT id FROM notes WHERE source_path = :p"), {"p": path})
        ).scalar_one()
    original = (await client.get(f"/notes/{note_id}")).json()
    search = (
        "SELECT count(*) FROM chunks WHERE note_id = '{id}' "
        "AND tsv @@ websearch_to_tsquery('english', '{q}')"
    )
    assert await _scalar(app, search.format(id=note_id, q="rebalanced")) > 0

    await client.put(
        f"/notes/{note_id}",
        json={"title": original["title"], "content": "replaced entirely", "base_version": 1},
    )
    assert await _scalar(app, search.format(id=note_id, q="rebalanced")) == 0

    restored = (await client.post(f"/notes/{note_id}/restore", json={"version": 1})).json()

    assert restored["content"] == original["content"]
    assert restored["title"] == original["title"]
    assert restored["tags"] == original["tags"]
    assert await _scalar(app, search.format(id=note_id, q="rebalanced")) > 0


async def test_cli_imports_a_folder_with_one_command(
    app: FastAPI, database_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from second_brain import cli

    (tmp_path / "one.md").write_text("a note from the command line", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("EMBEDDER", "fake")
    monkeypatch.setenv("CHAT", "fake")
    get_settings.cache_clear()
    try:
        code = await cli._import(tmp_path, quiet=True, titles=True)
    finally:
        get_settings.cache_clear()

    assert code == 0
    assert await _scalar(app, "SELECT ai_title FROM notes") == "About a note from the command line"
    assert await _scalar(app, "SELECT count(*) FROM jobs") == 0
    assert await _scalar(app, "SELECT count(*) FROM notes") == 1


async def test_cli_can_leave_titles_queued_and_run_them_later(
    app: FastAPI,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from second_brain import cli

    (tmp_path / "one.md").write_text("title me later", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("EMBEDDER", "fake")
    monkeypatch.setenv("CHAT", "fake")
    get_settings.cache_clear()
    try:
        assert await cli._import(tmp_path, quiet=True, titles=False) == 0
        assert await _scalar(app, "SELECT count(*) FROM jobs") == 1
        async with app.state.engine.begin() as conn:
            await conn.execute(text("UPDATE jobs SET status = 'failed', attempts = 5"))

        assert await cli._run_jobs(retry_failed=False, quiet=True) == 0
        assert await _scalar(app, "SELECT ai_title FROM notes") is None
        assert await cli._run_jobs(retry_failed=True, quiet=True) == 0
    finally:
        get_settings.cache_clear()

    assert await _scalar(app, "SELECT ai_title FROM notes") == "About title me later"
    assert "1 titled, 0 still queued, 0 given up" in capsys.readouterr().out
