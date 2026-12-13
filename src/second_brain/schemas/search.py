"""Response models for search."""

import uuid
from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from second_brain.services.retrieval import Hit, Mode


class HitNote(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    ai_title: str | None
    kind: str
    tags: list[str]
    source_path: str | None
    source_url: str | None
    created_at: datetime
    updated_at: datetime


class Scores(BaseModel):
    """Each is present when the mode computed it and the chunk appeared in that list."""

    model_config = ConfigDict(from_attributes=True)

    fts_rank: float | None = Field(description="ts_rank_cd; higher is better")
    vector_distance: float | None = Field(description="Cosine distance; lower is better")
    fused_score: float | None = Field(description="Reciprocal Rank Fusion; higher is better")
    rerank_score: float | None = Field(description="Cross-encoder, 0 to 1; higher is better")


class HitOut(BaseModel):
    chunk_id: int
    heading_path: str
    text: str
    note: HitNote
    scores: Scores

    @classmethod
    def from_hit(cls, hit: Hit) -> Self:
        return cls(
            chunk_id=hit.chunk.id,
            heading_path=hit.chunk.heading_path,
            text=hit.chunk.text,
            note=HitNote.model_validate(hit.note),
            scores=Scores.model_validate(hit.scores),
        )


class SearchOut(BaseModel):
    mode: Mode
    hits: list[HitOut]
