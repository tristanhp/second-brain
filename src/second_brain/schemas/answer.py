"""What the chat model returns (drafts) and what `/ask` returns (results)."""

from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from second_brain.schemas.notes import NoteOut
from second_brain.schemas.search import HitNote
from second_brain.services.query_plan import QueryPlan

# ---- Model output. Each is the whole of what a model call may return. ----


class PlanDraft(BaseModel):
    """The analysis step's reading of a typed question."""

    search_text: str = Field(
        description="For a list: words the notes must contain; empty to list by date alone"
    )
    date_from: date | None = Field(description="First day of the period asked about, if any")
    date_to: date | None = Field(description="Last day of the period asked about, if any")
    intent: Literal["answer", "list"] = Field(
        description="'list' for 'what did I capture / which notes ...', else 'answer'"
    )


class CitationDraft(BaseModel):
    source: str = Field(description="The label of the source, such as S1")
    quote: str = Field(description="Text copied exactly from that source")


class StatementDraft(BaseModel):
    text: str
    citations: list[CitationDraft]


class AnswerDraft(BaseModel):
    outcome: Literal["answered", "not_answerable"]
    statements: list[StatementDraft]


# ---- The request and result of `POST /ask`. ----


class AskRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    question: str = Field(min_length=1, max_length=1000)
    analyze: bool = Field(
        default=False, description="Let a model read dates and intent out of the question"
    )
    date_from: date | None = Field(default=None, alias="from")
    date_to: date | None = Field(default=None, alias="to")
    tags: list[str] = Field(default_factory=list, description="All must match")

    @model_validator(mode="after")
    def _ordered_dates(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("from is after to")
        return self


class CitationOut(BaseModel):
    source: str
    chunk_id: int
    heading_path: str
    note: HitNote
    quote: str


class StatementOut(BaseModel):
    text: str
    citations: list[CitationOut]


class AskResult(BaseModel):
    outcome: Literal["answered", "partial", "not_found", "list"]
    reason: Literal["no_match", "not_answerable", "unverified"] | None = Field(
        default=None, description="Why the outcome is not_found"
    )
    statements: list[StatementOut] = []
    notes: list[NoteOut] = Field(default=[], description="For a list: the first page of matches")
    total: int | None = Field(default=None, description="For a list: how many notes match")
    plan: QueryPlan = Field(description="The plan the question was answered from")


class Progress(BaseModel):
    step: Literal["analyzing", "searching", "writing", "checking"]
