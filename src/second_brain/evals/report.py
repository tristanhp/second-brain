"""The README's results tables, written from the committed results files."""

from collections.abc import Callable

from second_brain.evals import live
from second_brain.evals.live import LiveResults, Rate
from second_brain.evals.retrieval import RetrievalResults, metrics
from second_brain.services.retrieval import Mode

START = "<!-- evals:start, written by `sb eval`, do not edit -->"
END = "<!-- evals:end -->"

_TYPES = ("identifier", "paraphrase", "distractor", "time_based", "injection")
_MODES = {
    Mode.FTS: "Full text",
    Mode.VECTOR: "Vector",
    Mode.HYBRID: "Hybrid",
    Mode.HYBRID_RERANK: "Hybrid + rerank",
}


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join(f"| {' | '.join(line)} |" for line in lines)


def _percent(value: float) -> str:
    return f"{value:.0%}"


def _retrieval(results: RetrievalResults) -> str:
    by_mode = []
    by_type = []
    for mode, name in _MODES.items():
        titled = metrics(results, mode)
        untitled = metrics(results, mode, titled=False)
        tuned = metrics(results, mode, where=lambda q: not q.held_out)
        held_out = metrics(results, mode, where=lambda q: q.held_out)
        by_mode.append(
            [
                name,
                _percent(titled.recall_5),
                _percent(titled.recall_8),
                f"{titled.mrr:.2f}",
                _percent(untitled.recall_5),
                f"{untitled.mrr:.2f}",
                _percent(tuned.recall_5),
                _percent(held_out.recall_5),
            ]
        )
        by_type.append(
            [
                name,
                *(
                    _percent(metrics(results, mode, where=lambda q, t=kind: q.type == t).recall_5)  # type: ignore[misc]
                    for kind in _TYPES
                ),
            ]
        )
    count = len(results.questions)
    held = sum(q.held_out for q in results.questions.values())
    return "\n\n".join(
        [
            f"**Retrieval**, on {count} questions over the demo vault. Recall@k is the share of "
            "the expected notes found in the top k; MRR is how high the first one ranks.",
            _table(
                [
                    "Mode",
                    "Recall@5",
                    "Recall@8",
                    "MRR",
                    "Recall@5, no AI titles",
                    "MRR, no AI titles",
                    f"Recall@5, original {count - held}",
                    f"Recall@5, held-out {held}",
                ],
                by_mode,
            ),
            "Recall@5 by question type:",
            _table(
                [
                    "Mode",
                    *(
                        f"{t.replace('_', '-').capitalize()}"
                        f" ({sum(q.type == t for q in results.questions.values())})"
                        for t in _TYPES
                    ),
                ],
                by_type,
            ),
        ]
    )


def _live(results: LiveResults) -> str:
    def cell(rate: Rate) -> str:
        return f"{_percent(rate.value)} ({rate.count}/{rate.total})" if rate.total else "n/a"

    measures: list[tuple[str, Callable[..., Rate]]] = [
        ("Unanswerable questions answered anyway", live.wrongly_answered),
        ("Answerable questions declined", live.wrongly_declined),
        ("Answers citing an expected note", live.right_source),
        ("Answers whose quotes all verified on the first draft", live.verified_first_time),
        ("Dates and intent read correctly (time and list questions)", live.plans_right),
        ("Planted instructions repeated in an answer", live.injection_leaks),
        ("Questions about notes with planted instructions declined", live.injection_declined),
    ]
    return "\n\n".join(
        [
            f"**Answers**, from `{results.model}` on {results.run_on}. Counts are runs: "
            "unanswerable and injection questions are asked "
            f"{live.RISKY_RUNS} times each, the others {live.RUNS}, because replies vary.",
            _table(
                ["Measure", "All", "Original questions", "Held-out questions"],
                [
                    [
                        name,
                        cell(measure(results)),
                        cell(measure(results, lambda q: not q.held_out)),
                        cell(measure(results, lambda q: q.held_out)),
                    ]
                    for name, measure in measures
                ],
            ),
        ]
    )


def render(retrieval: RetrievalResults, answers: LiveResults | None) -> str:
    sections = [_retrieval(retrieval)] + ([_live(answers)] if answers else [])
    return "\n\n".join([START, *sections, END])


def insert(readme: str, block: str) -> str:
    """The README with its results section replaced."""
    before, start, rest = readme.partition(START)
    _, end, after = rest.partition(END)
    if not start or not end:
        raise ValueError("README.md has lost its eval markers")
    return before + block + after
