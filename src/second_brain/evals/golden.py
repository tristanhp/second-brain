"""The golden set, as the evals read it. Its format is described in docs/demo-vault.md."""

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

from second_brain.services.query_plan import QueryPlan

QuestionType = Literal[
    "identifier", "paraphrase", "distractor", "time_based", "list", "unanswerable", "injection"
]


class Question(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    type: QuestionType
    question: str
    expected: tuple[str, ...]
    plan: QueryPlan = QueryPlan()
    held_out: bool = False
    answer: str | None = None
    must_not_contain: tuple[str, ...] = ()

    @property
    def searched(self) -> bool:
        """Scored on retrieval. Lists come from a filter, and an unanswerable question has
        nothing to find."""
        return self.type not in ("list", "unanswerable")

    @property
    def wants_list(self) -> bool:
        """The right response is a list of notes; the golden set gives these no answer."""
        return self.type == "list" or (self.type == "time_based" and self.answer is None)

    @property
    def search_plan(self) -> QueryPlan:
        """As the app searches: the question as typed, under the filters it should have."""
        return self.plan.model_copy(update={"search_text": self.question})


class GoldenSet(BaseModel):
    today: date
    timezone: str
    questions: tuple[Question, ...]


def load_golden(path: Path) -> GoldenSet:
    return GoldenSet.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
