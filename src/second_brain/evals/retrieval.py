"""How well each search mode finds the expected notes, with and without AI titles.

What is stored per question is the rank of each expected note that was found, among the
distinct notes of the 8 chunks a search returns. Every metric is computed from those, so a
results file can be read, compared and reported without running anything.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from second_brain.evals.golden import Question, QuestionType
from second_brain.evals.workspace import Workspace
from second_brain.services.retrieval import DEFAULT_K, Hit, Mode

Ranks = list[int]


class Scored(BaseModel):
    """What the metrics need to know about a question."""

    type: QuestionType
    held_out: bool
    expected: int


class Floor(BaseModel):
    """The relevance floor's two sides: what it must let through, and what it lets through."""

    lowest_answerable: float
    answerable_stopped: list[str]
    unanswerable_passed: int
    unanswerable: int


class Variant(BaseModel):
    """One state of the index: with or without AI titles."""

    ranks: dict[Mode, dict[str, Ranks]]


class RetrievalResults(BaseModel):
    questions: dict[str, Scored]
    titled: Variant
    untitled: Variant
    floor: Floor
    wrong_lists: list[str]


@dataclass(frozen=True)
class Metrics:
    questions: int
    recall_5: float
    recall_8: float
    mrr: float


def recall(ranks: Ranks, expected: int, k: int) -> float:
    """Of the expected notes that could fit in the top `k`, the share that are there."""
    return sum(rank <= k for rank in ranks) / min(k, expected)


def note_ranks(hits: Iterable[Hit], expected: Iterable[str]) -> Ranks:
    """Where the expected notes come among the distinct notes of the hits, from 1."""
    order = list(dict.fromkeys(hit.note.source_path for hit in hits))
    return sorted(order.index(path) + 1 for path in expected if path in order)


def metrics(
    results: RetrievalResults,
    mode: Mode,
    *,
    titled: bool = True,
    where: Callable[[Scored], bool] = lambda _: True,
) -> Metrics:
    variant = results.titled if titled else results.untitled
    chosen = [
        (variant.ranks[mode][question_id], question.expected)
        for question_id, question in results.questions.items()
        if where(question)
    ]
    count = len(chosen)
    return Metrics(
        questions=count,
        recall_5=sum(recall(ranks, expected, 5) for ranks, expected in chosen) / count,
        recall_8=sum(recall(ranks, expected, 8) for ranks, expected in chosen) / count,
        mrr=sum(1 / min(ranks) if ranks else 0.0 for ranks, _ in chosen) / count,
    )


async def run_retrieval(workspace: Workspace, log: Callable[[str], None]) -> RetrievalResults:
    """Measure the untitled index, add the titles, and measure again."""
    questions = workspace.golden.questions
    searched = [q for q in questions if q.searched]
    log("without AI titles")
    untitled, _ = await _variant(workspace, searched)
    await workspace.add_titles()
    log("with AI titles")
    titled, answerable = await _variant(workspace, searched)
    unanswerable = [
        _top_score(await workspace.search.search(q.search_plan))
        for q in questions
        if q.type == "unanswerable"
    ]
    floor = workspace.relevance_floor
    return RetrievalResults(
        questions={
            q.id: Scored(type=q.type, held_out=q.held_out, expected=len(q.expected))
            for q in searched
        },
        titled=titled,
        untitled=untitled,
        floor=Floor(
            lowest_answerable=min(answerable.values()),
            answerable_stopped=[i for i, top in answerable.items() if top < floor],
            unanswerable_passed=sum(top >= floor for top in unanswerable),
            unanswerable=len(unanswerable),
        ),
        wrong_lists=[
            q.id for q in questions if q.type == "list" and not await _exact(workspace, q)
        ],
    )


async def _variant(
    workspace: Workspace, questions: list[Question]
) -> tuple[Variant, dict[str, float]]:
    """Every question in every mode, and the reranker's top score for each."""
    ranks: dict[Mode, dict[str, Ranks]] = {mode: {} for mode in Mode}
    top_scores: dict[str, float] = {}
    for mode in Mode:
        for q in questions:
            hits = await workspace.search.search(q.search_plan, mode, DEFAULT_K)
            ranks[mode][q.id] = note_ranks(hits, q.expected)
            if mode is Mode.HYBRID_RERANK:
                top_scores[q.id] = _top_score(hits)
    return Variant(ranks=ranks), top_scores


def _top_score(hits: Iterable[Hit]) -> float:
    return max((hit.scores.rerank_score or 0.0 for hit in hits), default=0.0)


async def _exact(workspace: Workspace, question: Question) -> bool:
    """A list question's filter returns its complete set, and nothing else."""
    notes, total = await workspace.notes.list_notes(question.plan, limit=200)
    return total == len(question.expected) and {n.source_path for n in notes} == set(
        question.expected
    )


def load_retrieval(path: Path) -> RetrievalResults:
    return RetrievalResults.model_validate_json(path.read_text(encoding="utf-8"))
