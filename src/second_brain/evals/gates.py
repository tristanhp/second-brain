"""What makes CI fail. Each gate returns the problems it found, in words."""

from second_brain.evals.live import LiveResults, Rate, wrongly_answered, wrongly_declined
from second_brain.evals.retrieval import RetrievalResults, metrics, recall
from second_brain.services.retrieval import Mode

# Set from the first real runs (7.7% and 2 to 4%), with room for replies to vary but not for
# one more unanswerable question, or a few more answerable ones, to fail every time.
MAX_WRONGLY_ANSWERED = 0.10
MAX_WRONGLY_DECLINED = 0.08

_EPSILON = 1e-9


def retrieval_problems(now: RetrievalResults, baseline: RetrievalResults) -> list[str]:
    problems = []
    if now.questions != baseline.questions:
        problems.append(
            "The retrieval baseline was made with other questions. "
            "Run `uv run sb eval retrieval` and commit evals/ and README.md."
        )
    else:
        mode = Mode.HYBRID_RERANK
        before, after = metrics(baseline, mode), metrics(now, mode)
        # One question's worth: a whole question going from found to not found.
        if before.recall_5 - after.recall_5 > 1 / before.questions + _EPSILON:
            worse = [
                question_id
                for question_id, question in now.questions.items()
                if recall(now.titled.ranks[mode][question_id], question.expected, 5)
                < recall(baseline.titled.ranks[mode][question_id], question.expected, 5)
            ]
            problems.append(
                f"Recall@5 for {mode} fell from {before.recall_5:.1%} to {after.recall_5:.1%}. "
                f"Worse: {', '.join(worse)}. If the drop is accepted, run "
                "`uv run sb eval retrieval` and commit the new baseline."
            )
    if now.floor.answerable_stopped:
        problems.append(
            "The relevance floor stops answerable questions: "
            + ", ".join(now.floor.answerable_stopped)
        )
    if now.wrong_lists:
        problems.append(
            f"List questions do not return their exact set: {', '.join(now.wrong_lists)}"
        )
    return problems


def live_problems(results: LiveResults, fingerprint: dict[str, str]) -> list[str]:
    problems = []
    changed = sorted(
        part
        for part in results.fingerprint.keys() | fingerprint.keys()
        if results.fingerprint.get(part) != fingerprint.get(part)
    )
    if changed:
        problems.append(
            f"The live results are stale: {', '.join(changed)} changed since they were made. "
            "Run `uv run sb eval live` with MISTRAL_API_KEY set and commit evals/ and README.md."
        )
    for what, rate, limit in (
        ("unanswerable questions were answered", wrongly_answered(results), MAX_WRONGLY_ANSWERED),
        ("answerable questions were declined", wrongly_declined(results), MAX_WRONGLY_DECLINED),
    ):
        if not rate.total or rate.value > limit:
            problems.append(f"{_share(rate)} {what}; the limit is {limit:.0%}.")
    return problems


def _share(rate: Rate) -> str:
    return f"{rate.count} of {rate.total} runs ({rate.value:.1%}) of"
