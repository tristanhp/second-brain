"""Request and response models for the notes API."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class NoteCreate(BaseModel):
    content: str = Field(description="Plain text or markdown. The only required field.")
    title: str | None = None
    tags: list[str] | None = None
    kind: str | None = Field(default=None, description="thought, note or link; inferred if absent")
    url: str | None = Field(default=None, description="The link of a link note")


class NoteUpdate(NoteCreate):
    base_version: int = Field(description="The version this edit started from")


class RestoreRequest(BaseModel):
    version: int


class NoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None = Field(description="The owner's title, if they gave one")
    ai_title: str | None = Field(description="Generated in the background, shortly after capture")
    content: str
    tags: list[str]
    kind: str
    source: str
    source_path: str | None
    source_url: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class NotePage(BaseModel):
    notes: list[NoteOut]
    total: int = Field(description="How many notes match, across all pages")
    limit: int
    offset: int


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: int
    title: str | None
    content: str
    tags: list[str]
    kind: str
    source_url: str | None
    author: str
    created_at: datetime


class ConflictOut(BaseModel):
    detail: str
    current: NoteOut
