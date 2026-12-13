"""The `sb` command line: import a markdown folder, run queued jobs, fetch the reranker."""

import argparse
import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from second_brain.config import get_settings
from second_brain.db.engine import create_engine, create_session_factory
from second_brain.providers.factory import build_chat, build_embedder
from second_brain.services.importer import import_folder
from second_brain.services.jobs import Job, JobQueue, Outcome, Worker
from second_brain.services.notes import ImportStatus, NoteService
from second_brain.services.rerank import RerankerFilesError, fetch_files, load_token_counter
from second_brain.services.titling import TitlingService


@dataclass(frozen=True)
class _Services:
    notes: NoteService
    queue: JobQueue
    worker: Worker


@asynccontextmanager
async def _services() -> AsyncIterator[_Services]:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    sessions = create_session_factory(engine)
    notes = NoteService(
        sessions,
        build_embedder(settings),
        load_token_counter(settings),
        duplicate_window_minutes=settings.duplicate_window_minutes,
        timezone=ZoneInfo(settings.timezone),
    )
    queue = JobQueue(sessions)
    titling = TitlingService(notes, build_chat(settings), queue)
    try:
        yield _Services(notes, queue, Worker(queue, titling.run))
    finally:
        await engine.dispose()


async def _drain(services: _Services, quiet: bool) -> int:
    """Run the queued jobs and report. Returns 1 if any attempt failed."""
    outcomes: list[Outcome] = []

    def show(job: Job, outcome: Outcome) -> None:
        outcomes.append(outcome)
        if not quiet:
            left = f"{len(outcomes):>6}"
            print(f"{left}  {outcome.value:<6}  note {job.note_id}", flush=True)

    await services.worker.drain(show)
    counts = await services.queue.counts()
    print(
        f"{outcomes.count(Outcome.DONE)} titled, {counts['pending']} still queued, "
        f"{counts['failed']} given up"
    )
    return 1 if Outcome.FAILED in outcomes else 0


async def _import(folder: Path, quiet: bool, titles: bool) -> int:
    def show(path: str, status: ImportStatus | None) -> None:
        if not quiet:
            print(f"{status.value if status else 'failed':>16}  {path}")

    async with _services() as services:
        summary = await import_folder(services.notes, folder, on_file=show)
        print(
            ", ".join(f"{count} {status.value}" for status, count in sorted(summary.counts.items()))
        )
        for path, reason in summary.failures:
            print(f"failed: {path}: {reason}", file=sys.stderr)
        # Every note is saved before any title is asked for, so stopping here loses nothing.
        failed = await _drain(services, quiet) if titles else 0
    return 1 if summary.failures or failed else 0


async def _run_jobs(retry_failed: bool, quiet: bool) -> int:
    async with _services() as services:
        if retry_failed:
            print(f"{await services.queue.retry_failed()} failed jobs queued again")
        return await _drain(services, quiet)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sb", description="Second Brain command line")
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="import a markdown folder (one way, additive)")
    importer.add_argument("folder", type=Path)
    importer.add_argument("-q", "--quiet", action="store_true", help="print only the summary")
    importer.add_argument(
        "--no-titles", action="store_true", help="leave the AI titles queued for later"
    )
    runner = commands.add_parser("run-jobs", help="run the queued jobs now")
    runner.add_argument("--retry-failed", action="store_true", help="also retry given-up jobs")
    runner.add_argument("-q", "--quiet", action="store_true", help="print only the summary")
    commands.add_parser("fetch-reranker", help="download the pinned reranker model")
    args = parser.parse_args(argv)

    try:
        if args.command == "fetch-reranker":
            for path in fetch_files(get_settings()):
                print(path)
            return 0
        if args.command == "run-jobs":
            return asyncio.run(_run_jobs(args.retry_failed, args.quiet))
        if not args.folder.is_dir():
            parser.error(f"{args.folder} is not a folder")
        return asyncio.run(_import(args.folder, args.quiet, not args.no_titles))
    except RerankerFilesError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
