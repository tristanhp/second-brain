"""One-way import of a markdown folder, through the same path as capture.

The file format is specified in docs/demo-vault.md. Every frontmatter field is optional, so
an Obsidian vault imports as it is. Notes are keyed by their path relative to the folder.
Re-import is additive: a note whose file is gone stays, and a file whose note was deleted in
the app is skipped.
"""

import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml

from second_brain.services.notes import (
    ImportStatus,
    NoteDraft,
    NoteError,
    NoteService,
)


@dataclass(frozen=True)
class ParsedFile:
    draft: NoteDraft
    created_at: datetime | None
    updated_at: datetime | None


@dataclass
class ImportSummary:
    counts: Counter[ImportStatus] = field(default_factory=Counter)
    failures: list[tuple[str, str]] = field(default_factory=list)


def parse_markdown(text: str) -> ParsedFile:
    """Split optional YAML frontmatter from the body; a leading `# heading` is the title."""
    meta: dict[str, Any] = {}
    body = text
    if text.startswith("---\n"):
        header, separator, rest = text[4:].partition("\n---\n")
        if separator:
            loaded = yaml.safe_load(header) or {}
            if not isinstance(loaded, dict):
                raise ValueError("frontmatter is not a mapping")
            meta, body = loaded, rest
    title = None
    stripped = body.lstrip()
    if stripped.startswith("# "):
        first, _, remainder = stripped.partition("\n")
        title, body = first[2:].strip(), remainder
    tags = meta.get("tags")
    draft = NoteDraft(
        content=body,
        title=title,
        tags=[str(t) for t in tags] if isinstance(tags, list) else None,
        kind=meta.get("kind"),
        url=meta.get("url"),
    )
    return ParsedFile(draft, _moment(meta.get("created")), _moment(meta.get("updated")))


def _moment(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    return None


def _scan(folder: Path) -> list[tuple[str, str, datetime]]:
    return [
        (
            path.relative_to(folder).as_posix(),
            path.read_text(encoding="utf-8"),
            datetime.fromtimestamp(path.stat().st_mtime, tz=UTC),
        )
        for path in sorted(folder.rglob("*.md"))
    ]


async def import_folder(
    service: NoteService,
    folder: Path,
    *,
    on_file: Callable[[str, ImportStatus | None], None] | None = None,
) -> ImportSummary:
    summary = ImportSummary()
    # Disk reads happen in a thread so the event loop is never blocked (async throughout).
    for relative, text, modified in await asyncio.to_thread(_scan, folder):
        try:
            parsed = parse_markdown(text)
            created = parsed.created_at or modified
            status = await service.import_note(
                relative, parsed.draft, created_at=created, updated_at=parsed.updated_at
            )
        except (ValueError, NoteError, yaml.YAMLError) as exc:
            summary.failures.append((relative, str(exc)))
            if on_file:
                on_file(relative, None)
            continue
        summary.counts[status] += 1
        if on_file:
            on_file(relative, status)
    return summary
