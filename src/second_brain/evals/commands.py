"""`sb eval retrieval`, `sb eval live` and `sb eval check`."""

import asyncio
import sys
from pathlib import Path

from pydantic import BaseModel

from second_brain.config import ChatKind, EmbedderKind, Settings
from second_brain.evals.cache import CacheMissError
from second_brain.evals.database import throwaway_database
from second_brain.evals.fingerprint import fingerprint
from second_brain.evals.gates import live_problems, retrieval_problems
from second_brain.evals.live import RetryingChat, load_live, run_live
from second_brain.evals.report import insert, render
from second_brain.evals.retrieval import load_retrieval, run_retrieval
from second_brain.evals.workspace import Paths, open_workspace
from second_brain.providers.base import ProviderError
from second_brain.providers.factory import build_chat, build_embedder


def run(verb: str, settings: Settings) -> int:
    paths = Paths(Path.cwd())
    if not paths.golden.is_file():
        print("Run this from the repository root: evals/golden.yaml is not here.", file=sys.stderr)
        return 2
    # Results from the fakes would look real once committed.
    settings = settings.model_copy(
        update={"embedder": EmbedderKind.MISTRAL, "chat": ChatKind.MISTRAL}
    )
    command = {"retrieval": _retrieval, "live": _live, "check": _check}[verb]
    try:
        with throwaway_database(settings.database_url, "second_brain_eval") as url:
            return asyncio.run(command(settings, url, paths))
    except (CacheMissError, ProviderError) as exc:
        print(exc, file=sys.stderr)
        return 1


def _log(line: str) -> None:
    print(line, flush=True)


def _write(path: Path, results: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(results.model_dump_json(indent=1) + "\n", encoding="utf-8")


def _expected_readme(paths: Paths) -> str:
    answers = load_live(paths.live) if paths.live.exists() else None
    return insert(
        paths.readme.read_text(encoding="utf-8"), render(load_retrieval(paths.retrieval), answers)
    )


async def _retrieval(settings: Settings, url: str, paths: Paths) -> int:
    """Measure retrieval, fetching what the caches lack, and make it the new baseline."""
    async with open_workspace(
        settings, url, paths, embedder=build_embedder(settings), chat=build_chat(settings)
    ) as workspace:
        results = await run_retrieval(workspace, _log)
        workspace.embedder.save()
        workspace.titles.save()
    _write(paths.retrieval, results)
    paths.readme.write_text(_expected_readme(paths), encoding="utf-8")
    print(render(results, None))
    print(
        f"Floor: lowest answerable top score {results.floor.lowest_answerable:.2g}, "
        f"{results.floor.unanswerable_passed} of {results.floor.unanswerable} unanswerable pass"
    )
    return 0


async def _live(settings: Settings, url: str, paths: Paths) -> int:
    """Answer the golden questions on the real model and record the rates."""
    chat = RetryingChat(build_chat(settings))
    async with open_workspace(settings, url, paths) as workspace:
        await workspace.add_titles()
        results, answers = await run_live(
            settings,
            workspace,
            chat,
            await fingerprint(settings, workspace),
            _log,
        )
    _write(paths.live, results)
    paths.answers.write_text(answers, encoding="utf-8")
    paths.readme.write_text(_expected_readme(paths), encoding="utf-8")
    print(render(load_retrieval(paths.retrieval), results))
    print(f"The answers themselves are in {paths.answers}")
    return 0


async def _check(settings: Settings, url: str, paths: Paths) -> int:
    """Everything CI gates on. Needs no key: a missing cache entry is an error."""
    async with open_workspace(settings, url, paths) as workspace:
        results = await run_retrieval(workspace, _log)
        current = await fingerprint(settings, workspace)
    problems = retrieval_problems(results, load_retrieval(paths.retrieval))
    problems += live_problems(load_live(paths.live), current)
    if _expected_readme(paths) != paths.readme.read_text(encoding="utf-8"):
        problems.append(
            "README.md does not match evals/results. Its tables are written by `sb eval`."
        )
    for problem in problems:
        print(f"FAILED: {problem}", file=sys.stderr)
    if not problems:
        print("Evals pass.")
    return 1 if problems else 0
