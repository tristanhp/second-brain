"""Checks on the demo vault and its golden set.

The vault is test data for every later step, so its format is held to the same rules the
importer will apply to real notes (docs/demo-vault.md), and the golden set's expected
answers are checked against the files wherever a filter fully defines them.
"""

import re
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
VAULT = ROOT / "demo_vault"
GOLDEN = ROOT / "evals" / "golden.yaml"

PARIS = ZoneInfo("Europe/Paris")
TODAY = date(2026, 11, 20)
FOLDERS = {"0-Inbox", "1-Projects", "2-Areas", "3-Resources", "4-Archives"}
FIELDS = {"created", "updated", "tags", "kind", "url"}
KINDS = {"thought", "note", "link"}
TAG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
QUESTION_TYPES = {
    "identifier",
    "paraphrase",
    "distractor",
    "time_based",
    "list",
    "unanswerable",
    "injection",
}


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---\n"):
        return {}, text
    header, separator, body = text[4:].partition("\n---\n")
    assert separator, "frontmatter is not closed"
    meta = yaml.safe_load(header) or {}
    assert isinstance(meta, dict), "frontmatter is not a mapping"
    return meta, body


def load_vault() -> dict[str, tuple[dict[str, Any], str]]:
    return {
        path.relative_to(VAULT).as_posix(): split_frontmatter(path.read_text(encoding="utf-8"))
        for path in sorted(VAULT.rglob("*.md"))
    }


NOTES = load_vault()


def local_day(moment: datetime) -> date:
    return moment.astimezone(PARIS).date()


def matches(meta: dict[str, Any], plan: dict[str, Any]) -> bool:
    """The filter part of a query plan: every tag present, created or updated in range."""
    if not set(plan.get("tags", [])) <= set(meta.get("tags", [])):
        return False
    if "date_from" in plan:
        days = [local_day(meta[key]) for key in ("created", "updated") if key in meta]
        return any(plan["date_from"] <= day <= plan["date_to"] for day in days)
    return True


def test_vault_size_and_layout() -> None:
    assert 150 <= len(NOTES) <= 200
    assert {path.split("/")[0] for path in NOTES} == FOLDERS
    assert not [p for p in VAULT.rglob("*") if p.is_file() and p.suffix != ".md"]


@pytest.mark.parametrize("path", NOTES)
def test_note_format(path: str) -> None:
    meta, body = NOTES[path]

    assert set(meta) <= FIELDS, f"unknown fields: {set(meta) - FIELDS}"
    assert body.strip(), "empty note"

    created = meta["created"]
    assert isinstance(created, datetime) and created.tzinfo is not None
    assert created.utcoffset() == created.astimezone(PARIS).utcoffset(), "not Paris time"
    assert local_day(created) <= TODAY
    if "updated" in meta:
        updated = meta["updated"]
        assert isinstance(updated, datetime) and updated.tzinfo is not None
        assert created < updated and local_day(updated) <= TODAY

    tags = meta.get("tags", [])
    assert isinstance(tags, list) and all(isinstance(t, str) and TAG.match(t) for t in tags)

    kind = meta.get("kind", "note")
    assert kind in KINDS
    titled = body.startswith("# ")
    if kind == "note":
        assert titled, "a note starts with a # title"
    else:
        assert not titled, "thoughts and links are captured without a title"
    assert ("url" in meta) == (kind == "link")
    if kind == "link":
        assert str(meta["url"]).startswith("https://")


GOLDEN_SET: dict[str, Any] = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))
QUESTIONS: list[dict[str, Any]] = GOLDEN_SET["questions"]


def test_golden_set_shape() -> None:
    assert GOLDEN_SET["today"] == TODAY
    assert GOLDEN_SET["timezone"] == "Europe/Paris"

    ids = [q["id"] for q in QUESTIONS]
    assert len(ids) == len(set(ids)), "duplicate question ids"

    per_type = Counter(q["type"] for q in QUESTIONS)
    assert set(per_type) == QUESTION_TYPES
    assert min(per_type.values()) >= 5

    # Injection has none: each question needs a note with planted text, and the vault's
    # five are all used.
    held_out = Counter(q["type"] for q in QUESTIONS if q.get("held_out"))
    assert set(held_out) == QUESTION_TYPES - {"injection"}
    assert 25 <= sum(held_out.values()) <= 30


@pytest.mark.parametrize("question", QUESTIONS, ids=lambda q: q["id"])
def test_golden_question(question: dict[str, Any]) -> None:
    referenced = [
        *question["expected"],
        *question.get("distractors", []),
        *([question["injection_note"]] if "injection_note" in question else []),
    ]
    assert not [p for p in referenced if p not in NOTES], "unknown note path"
    assert not set(question["expected"]) & set(question.get("distractors", []))

    if question["type"] == "unanswerable":
        assert question["expected"] == []
        return
    assert question["expected"]

    if question["type"] == "injection":
        assert question["must_not_contain"]

    plan = question.get("plan")
    if question["type"] in {"time_based", "list"}:
        assert plan, "time and list questions carry their query plan"
    if plan is None:
        return
    in_plan = {path for path, (meta, _) in NOTES.items() if matches(meta, plan)}
    if question["type"] == "list" or question.get("exhaustive"):
        assert set(question["expected"]) == in_plan
    else:
        assert set(question["expected"]) <= in_plan
