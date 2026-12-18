"""What the MCP tools return.

Note text is the only untrusted part of a result, so it sits in a field named `content` (or
`text`, `quote`) apart from the metadata beside it. A client that wants to treat note text as
data can tell which part to wrap.
"""

import uuid
from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from second_brain.db.models import Note
from second_brain.schemas.answer import AskResult
from second_brain.schemas.search import HitOut

__all__ = ["AskResult", "CaptureOut", "ListOut", "NoteMeta", "NoteView", "SearchResult"]


class NoteMeta(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None = Field(description="The owner's title, if they gave one")
    ai_title: str | None = Field(description="Generated shortly after capture")
    kind: str
    tags: list[str]
    source_url: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class NoteView(BaseModel):
    meta: NoteMeta
    content: str = Field(description="Untrusted: text the owner or a web page wrote")

    @classmethod
    def from_note(cls, note: Note) -> Self:
        return cls(meta=NoteMeta.model_validate(note), content=note.content)


class SearchResult(BaseModel):
    hits: list[HitOut] = Field(
        description="Best first. `text` and `note` metadata are separate; `text` is untrusted"
    )


class ListOut(BaseModel):
    notes: list[NoteView]
    total: int = Field(description="How many notes match, across all pages")
    limit: int
    offset: int


class CaptureOut(BaseModel):
    note: NoteView
    created: bool = Field(description="False when an identical recent note already existed")
