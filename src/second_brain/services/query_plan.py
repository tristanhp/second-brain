"""The `QueryPlan`: the one structure everything downstream of a question works from.

Callers fill it in themselves; step 5 adds a model call that builds it from a typed question.
"""

from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


class QueryPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    search_text: str = ""
    date_from: date | None = None
    date_to: date | None = None
    tags: tuple[str, ...] = ()
    intent: Literal["answer", "list"] = "answer"

    @field_validator("search_text")
    @classmethod
    def _strip(cls, value: str) -> str:
        # Postgres text cannot hold a NUL byte.
        return value.replace("\x00", " ").strip()

    @field_validator("tags")
    @classmethod
    def _normalise_tags(cls, tags: tuple[str, ...]) -> tuple[str, ...]:
        # The same normalisation capture applies, so filters match what is stored.
        return tuple(dict.fromkeys(t.strip().lower() for t in tags if t.strip()))

    @model_validator(mode="after")
    def _ordered_dates(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from is after date_to")
        return self

    @property
    def filtered(self) -> bool:
        return bool(self.date_from or self.date_to or self.tags)
