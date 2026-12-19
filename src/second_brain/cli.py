"""The `sb` command line: import notes, run queued jobs, manage tokens and OAuth grants, fetch
the reranker, run the evals."""

import argparse
import asyncio
import getpass
import re
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from second_brain.auth.oauth import OAuthService
from second_brain.auth.passwords import hash_password
from second_brain.auth.sessions import SessionService
from second_brain.auth.tokens import READ, WRITE, TokenError, TokenService
from second_brain.config import get_settings
from second_brain.db.engine import create_engine, create_session_factory
from second_brain.evals import commands as evals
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


_DURATION = re.compile(r"(\d+)([dh])")


def _expiry(text: str) -> datetime:
    """`90d` or `12h` from now."""
    match = _DURATION.fullmatch(text)
    if not match:
        raise argparse.ArgumentTypeError("use a number and d or h, such as 90d")
    amount = int(match[1])
    return datetime.now(UTC) + (
        timedelta(days=amount) if match[2] == "d" else timedelta(hours=amount)
    )


def _set_password() -> int:
    password = getpass.getpass("New owner password: ")
    if len(password) < 12:
        print("Use at least 12 characters.", file=sys.stderr)
        return 1
    if getpass.getpass("Again: ") != password:
        print("The two entries differ.", file=sys.stderr)
        return 1
    # Single quotes: an argon2 hash is full of `$`, which .env files and compose would
    # otherwise treat as a variable reference.
    print("Put this in your environment (.env), with SESSION_SECRET set to 32+ random characters:")
    print(f"OWNER_PASSWORD_HASH='{hash_password(password)}'")
    return 0


async def _token(args: argparse.Namespace) -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    sessions = create_session_factory(engine)
    tokens = TokenService(sessions)
    try:
        if args.verb == "create":
            scopes = [READ, WRITE] if args.write else [READ]
            raw, record = await tokens.create(args.name, scopes, args.expires_in)
            expires = record.expires_at or "never"
            print(f"{record.name} ({', '.join(record.scopes)}), expires {expires}")
            print(f"Token, shown once: {raw}")
        elif args.verb == "list":
            for t in await tokens.list_tokens():
                state = "revoked" if t.revoked_at else f"last used {t.last_used_at or 'never'}"
                print(f"{t.name}\t{t.prefix}...\t{','.join(t.scopes)}\t{state}")
        elif not await tokens.revoke(name=args.name):
            print(f"No live token named {args.name!r}", file=sys.stderr)
            return 1
        else:
            print(f"Revoked {args.name}")
        return 0
    except TokenError as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        await engine.dispose()


async def _oauth(args: argparse.Namespace) -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    oauth = OAuthService(create_session_factory(engine), settings)
    try:
        if args.verb == "list":
            for g in await oauth.list_grants():
                state = "revoked" if g.revoked_at else f"last used {g.last_used_at or 'never'}"
                print(f"{g.id}\t{g.client_name}\t{','.join(g.scopes)}\t{state}")
            return 0
        if not await oauth.revoke_grant(args.id):
            print(f"No live grant {args.id}", file=sys.stderr)
            return 1
        print(f"Revoked {args.id}")
        return 0
    finally:
        await engine.dispose()


async def _logout_everywhere() -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    try:
        await SessionService(create_session_factory(engine), settings).revoke_all()
    finally:
        await engine.dispose()
    print("Every session cookie is now invalid.")
    return 0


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
    commands.add_parser("set-password", help="print the OWNER_PASSWORD_HASH for a new password")
    commands.add_parser("logout-everywhere", help="invalidate every web session")
    token = commands.add_parser("token", help="manage API tokens").add_subparsers(
        dest="verb", required=True
    )
    create = token.add_parser("create", help="create a token; it is shown once")
    create.add_argument("name")
    create.add_argument("--write", action="store_true", help="also grant notes:write")
    create.add_argument("--expires-in", type=_expiry, help="such as 90d or 12h; default never")
    token.add_parser("list", help="list tokens")
    token.add_parser("revoke", help="revoke a token by name").add_argument("name")
    grants = commands.add_parser("oauth", help="manage apps connected by OAuth").add_subparsers(
        dest="verb", required=True
    )
    grants.add_parser("list", help="list grants; ids are what revoke takes")
    grants.add_parser("revoke", help="revoke a grant: its tokens stop working").add_argument(
        "id", type=uuid.UUID
    )
    commands.add_parser("fetch-reranker", help="download the pinned reranker model")
    evaluate = commands.add_parser("eval", help="measure retrieval and answers").add_subparsers(
        dest="verb", required=True
    )
    evaluate.add_parser("retrieval", help="measure retrieval and write the new baseline")
    evaluate.add_parser("live", help="answer the golden questions on the real model (costs)")
    evaluate.add_parser("check", help="fail if quality dropped or results are stale (CI)")
    args = parser.parse_args(argv)

    try:
        if args.command == "fetch-reranker":
            for path in fetch_files(get_settings()):
                print(path)
            return 0
        if args.command == "eval":
            return evals.run(args.verb, get_settings())
        if args.command == "set-password":
            return _set_password()
        if args.command == "token":
            return asyncio.run(_token(args))
        if args.command == "oauth":
            return asyncio.run(_oauth(args))
        if args.command == "logout-everywhere":
            return asyncio.run(_logout_everywhere())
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
