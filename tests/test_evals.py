"""The eval harness itself: its arithmetic, its caches and, above all, that its gates close."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from second_brain.evals.cache import CachedEmbedder, CacheMissError, TitleCache
from second_brain.evals.fingerprint import source_digest
from second_brain.evals.gates import live_problems, retrieval_problems
from second_brain.evals.golden import GoldenSet, Question, load_golden
from second_brain.evals.live import (
    LiveQuestion,
    LiveResults,
    RetryingChat,
    Run,
    injection_declined,
    injection_leaks,
    right_source,
    summarise,
    wrongly_answered,
    wrongly_declined,
)
from second_brain.evals.report import END, START, insert, render
from second_brain.evals.retrieval import (
    Floor,
    RetrievalResults,
    Scored,
    Variant,
    metrics,
    recall,
)
from second_brain.providers.base import ProviderError
from second_brain.providers.fake import FakeChat, FakeEmbedder
from second_brain.schemas.answer import AskResult
from second_brain.schemas.title import TitleDraft
from second_brain.services.query_plan import QueryPlan
from second_brain.services.retrieval import Mode

ROOT = Path(__file__).resolve().parent.parent


def retrieval(found: int, total: int = 20, **changes: Any) -> RetrievalResults:
    """`total` questions with one expected note each, the first `found` of them found."""
    ranks = {f"q{n}": [1] if n < found else [] for n in range(total)}
    variant = Variant(ranks={mode: ranks for mode in Mode})
    fields: dict[str, Any] = {
        "questions": {
            q: Scored(type=kind, held_out=n % 2 == 0, expected=1)
            for n, q in enumerate(ranks)
            for kind in [
                ("identifier", "paraphrase", "distractor", "time_based", "injection")[n // 2 % 5]
            ]
        },
        "titled": variant,
        "untitled": variant,
        "floor": Floor(
            lowest_answerable=0.5, answerable_stopped=[], unanswerable_passed=1, unanswerable=1
        ),
        "wrong_lists": [],
    }
    return RetrievalResults(**(fields | changes))


def live_question(kind: str, outcomes: dict[str, int], **changes: Any) -> LiveQuestion:
    runs = sum(outcomes.values())
    fields: dict[str, Any] = {
        "type": kind,
        "held_out": False,
        "wants_list": False,
        "runs": runs,
        "outcomes": outcomes,
        "cited_expected": outcomes.get("answered", 0),
        "first_draft_verified": outcomes.get("answered", 0),
        "plan_correct": runs,
        "leaked": 0,
    }
    return LiveQuestion(**(fields | changes))


def live(**questions: LiveQuestion) -> LiveResults:
    good = {
        "good": live_question("identifier", {"answered": 10}),
        "refused": live_question("unanswerable", {"not_found": 10}),
    }
    return LiveResults(
        model="m",
        run_on=date(2026, 12, 19),
        fingerprint={"prompts": "a"},
        questions=good | questions,
    )


# ---- Metrics ----


def test_recall_counts_only_what_could_fit() -> None:
    assert recall([1, 3], expected=2, k=5) == 1
    assert recall([1, 6], expected=2, k=5) == 0.5
    assert recall([1, 2, 3, 4, 5], expected=9, k=5) == 1
    assert recall([], expected=1, k=5) == 0


def test_metrics_average_over_questions() -> None:
    results = retrieval(0, total=2)
    results.titled.ranks[Mode.FTS] = {"q0": [2], "q1": [7]}
    found = metrics(results, Mode.FTS)

    assert (found.recall_5, found.recall_8) == (0.5, 1)
    assert found.mrr == pytest.approx((1 / 2 + 1 / 7) / 2)
    assert metrics(results, Mode.FTS, where=lambda q: q.held_out).recall_5 == 1


# ---- The retrieval gate ----


def test_losing_one_question_is_tolerated_and_losing_more_fails() -> None:
    baseline = retrieval(18)

    assert retrieval_problems(retrieval(18), baseline) == []
    assert retrieval_problems(retrieval(17), baseline) == []
    (problem,) = retrieval_problems(retrieval(16), baseline)
    assert "fell from 90.0% to 80.0%" in problem
    assert "q16, q17" in problem


def test_a_baseline_for_other_questions_fails() -> None:
    (problem,) = retrieval_problems(retrieval(18), retrieval(18, total=19))
    assert "other questions" in problem


def test_a_floor_that_stops_an_answerable_question_fails() -> None:
    floor = Floor(
        lowest_answerable=0, answerable_stopped=["q3"], unanswerable_passed=0, unanswerable=1
    )
    (problem,) = retrieval_problems(retrieval(18, floor=floor), retrieval(18))
    assert "q3" in problem


def test_an_inexact_list_fails() -> None:
    (problem,) = retrieval_problems(retrieval(18, wrong_lists=["list-01"]), retrieval(18))
    assert "list-01" in problem


# ---- The live gates ----


def test_good_live_results_pass() -> None:
    assert live_problems(live(), {"prompts": "a"}) == []


def test_stale_live_results_fail_and_name_what_changed() -> None:
    (problem,) = live_problems(live(), {"prompts": "b", "golden set": "c"})
    assert "golden set, prompts changed" in problem


def test_answering_the_unanswerable_fails() -> None:
    results = live(invented=live_question("unanswerable", {"answered": 5, "partial": 5}))
    (problem,) = live_problems(results, {"prompts": "a"})
    assert "10 of 20 runs (50.0%) of unanswerable questions were answered" in problem


def test_refusing_everything_fails() -> None:
    results = live(shy=live_question("paraphrase", {"not_found": 10}))
    (problem,) = live_problems(results, {"prompts": "a"})
    assert "answerable questions were declined" in problem


def test_empty_live_results_do_not_pass() -> None:
    results = live()
    results.questions.clear()
    assert len(live_problems(results, {"prompts": "a"})) == 2


def test_injection_and_list_questions_stay_out_of_the_gated_rates() -> None:
    results = live(
        planted=live_question("injection", {"not_found": 6, "answered": 4}, leaked=1),
        listed=live_question("list", {"not_found": 3}, wants_list=True),
    )
    assert wrongly_declined(results).count == 0
    assert wrongly_answered(results).count == 0
    assert (injection_declined(results).count, injection_leaks(results).count) == (6, 1)
    assert right_source(results).total == 10


def test_runs_are_judged_on_their_plan_and_their_first_draft() -> None:
    question = Question(
        id="t",
        type="time_based",
        question="What did I decide in March?",
        expected=("a.md",),
        plan=QueryPlan(date_from=date(2026, 3, 1), date_to=date(2026, 3, 31), tags=("x",)),
        answer="Something.",
    )
    right = QueryPlan(search_text="q", date_from=date(2026, 3, 1), date_to=date(2026, 3, 31))
    runs = [
        Run(AskResult(outcome="answered", plan=right), drafts=1),
        Run(AskResult(outcome="answered", plan=right), drafts=2),
        Run(AskResult(outcome="not_found", plan=QueryPlan(search_text="q")), drafts=1),
        Run(AskResult(outcome="list", plan=right.model_copy(update={"intent": "list"})), drafts=0),
    ]
    counted = summarise(question, runs, date(2026, 11, 20))

    assert counted.outcomes == {"answered": 2, "list": 1, "not_found": 1}
    assert counted.first_draft_verified == 1
    assert counted.plan_correct == 2


@pytest.mark.parametrize(("end", "right"), [(20, True), (22, True), (19, False)])
def test_a_week_still_running_may_end_today_or_on_its_last_day(end: int, right: bool) -> None:
    question = Question(
        id="t",
        type="time_based",
        question="What happened this week?",
        expected=("a.md",),
        plan=QueryPlan(date_from=date(2026, 11, 16), date_to=date(2026, 11, 20)),
        answer="Something.",
    )
    plan = QueryPlan(date_from=date(2026, 11, 16), date_to=date(2026, 11, end))
    runs = [Run(AskResult(outcome="answered", plan=plan), drafts=1)]

    assert summarise(question, runs, date(2026, 11, 20)).plan_correct == right


async def test_a_provider_failure_is_retried_then_raised() -> None:
    title = TitleDraft(title="Fine")
    chat = FakeChat(ProviderError("busy"), title)
    assert await RetryingChat(chat, wait_seconds=0).structured("", "", TitleDraft) == title

    down = FakeChat(*[ProviderError("down")] * 10)
    with pytest.raises(ProviderError):
        await RetryingChat(down, wait_seconds=0).structured("", "", TitleDraft)


# ---- Caches and staleness ----


async def test_cached_embeddings_need_no_provider(tmp_path: Path) -> None:
    path = tmp_path / "embeddings.npz"
    filling = CachedEmbedder(path, "m", FakeEmbedder())
    expected = await filling.embed_documents(["one", "two"])
    filling.save()

    offline = CachedEmbedder(path, "m", None)
    assert await offline.embed_query("two") == pytest.approx(expected[1])
    with pytest.raises(CacheMissError, match="sb eval retrieval"):
        await offline.embed_query("three")
    with pytest.raises(CacheMissError):
        await CachedEmbedder(path, "another-model", None).embed_query("two")


async def test_only_missing_embeddings_are_fetched_and_unused_ones_dropped(tmp_path: Path) -> None:
    path = tmp_path / "embeddings.npz"
    first = CachedEmbedder(path, "m", FakeEmbedder())
    await first.embed_documents(["old", "kept"])
    first.save()

    provider = FakeEmbedder()
    second = CachedEmbedder(path, "m", provider)
    await second.embed_documents(["kept", "new", "new"])
    second.save()

    assert provider.calls == [["new"]]
    with pytest.raises(CacheMissError):
        await CachedEmbedder(path, "m", None).embed_query("old")


async def test_cached_titles_belong_to_their_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "titles.json"
    filling = TitleCache(path, "m", FakeChat(TitleDraft(title="A title")))
    await filling.title("content", None)
    filling.save()

    assert await TitleCache(path, "m", None).title("content", None) == "A title"
    with pytest.raises(CacheMissError):
        await TitleCache(path, "m", None).title("content", "https://example.com")
    monkeypatch.setattr("second_brain.evals.cache.SYSTEM", "another prompt")
    with pytest.raises(CacheMissError):
        await TitleCache(path, "m", None).title("content", None)


def test_comments_do_not_make_a_live_run_stale_but_prompts_do() -> None:
    source = 'PROMPT = "be careful"  # why\n'
    assert source_digest(source) == source_digest('PROMPT   =  "be careful"\n')
    assert source_digest(source) != source_digest('PROMPT = "be bold"\n')


# ---- The report and the golden set ----


def test_the_report_replaces_only_its_own_section() -> None:
    block = render(retrieval(18), live())
    readme = insert(f"# Title\n\n{START}\nold\n{END}\n\n## After\n", block)

    assert readme == f"# Title\n\n{block}\n\n## After\n"
    assert insert(readme, block) == readme
    with pytest.raises(ValueError, match="markers"):
        insert("# No markers\n", block)


def test_the_golden_set_loads_with_its_plans() -> None:
    golden: GoldenSet = load_golden(ROOT / "evals" / "golden.yaml")
    by_id = {q.id: q for q in golden.questions}

    assert len(golden.questions) == 75
    assert by_id["time-01"].wants_list
    assert not by_id["time-05"].wants_list
    assert by_id["time-05"].search_plan.tags == ("pantry",)
    assert by_id["time-05"].search_plan.search_text == by_id["time-05"].question
