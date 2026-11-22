"""The `sb` command line: import a markdown folder."""

import argparse
import asyncio
import sys
from pathlib import Path

from second_brain.config import get_settings
from second_brain.db.engine import create_engine, create_session_factory
from second_brain.providers.factory import build_embedder
from second_brain.services.importer import import_folder
from second_brain.services.notes import ImportStatus, NoteService


async def _import(folder: Path, quiet: bool) -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    service = NoteService(
        create_session_factory(engine),
        build_embedder(settings),
        duplicate_window_minutes=settings.duplicate_window_minutes,
    )

    def show(path: str, status: ImportStatus | None) -> None:
        if not quiet:
            print(f"{status.value if status else 'failed':>16}  {path}")

    try:
        summary = await import_folder(service, folder, on_file=show)
    finally:
        await engine.dispose()

    print(", ".join(f"{count} {status.value}" for status, count in sorted(summary.counts.items())))
    for path, reason in summary.failures:
        print(f"failed: {path}: {reason}", file=sys.stderr)
    return 1 if summary.failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sb", description="Second Brain command line")
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="import a markdown folder (one way, additive)")
    importer.add_argument("folder", type=Path)
    importer.add_argument("-q", "--quiet", action="store_true", help="print only the summary")
    args = parser.parse_args(argv)

    if not args.folder.is_dir():
        parser.error(f"{args.folder} is not a folder")
    return asyncio.run(_import(args.folder, args.quiet))


if __name__ == "__main__":
    raise SystemExit(main())
