"""The job table, and the loop that works it.

The table is the queue and `Worker` only its consumer, so a job outlives the process that
should have run it: claiming one moves its `run_after` forward by a lease, and a job whose
process stopped mid-run is claimed again once the lease runs out. A finished job is deleted.

The loop never polls, because regular queries would keep a serverless database awake. It
drains what is due, then sleeps until the next `run_after`, or until `signal()` if nothing
is queued.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = logging.getLogger(__name__)

TITLE = "title"
MAX_ATTEMPTS = 5
# How long to wait after the first, second, third and fourth failed attempt.
BACKOFF = (
    timedelta(seconds=30),
    timedelta(minutes=2),
    timedelta(minutes=10),
    timedelta(hours=1),
)
# Well above what one job's model calls can take, each bounded by the provider timeout.
LEASE = timedelta(minutes=5)
# If the queue itself cannot be read, the database is down: try again after this.
_UNREACHABLE_RETRY_SECONDS = 60.0


class Outcome(StrEnum):
    DONE = "done"
    # The note changed while the job ran: run it again on the current version.
    STALE = "stale"
    FAILED = "failed"


@dataclass(frozen=True)
class Job:
    id: int
    note_id: uuid.UUID
    attempts: int


Handler = Callable[[Job], Awaitable[Outcome]]


async def enqueue_title(session: AsyncSession, note_id: uuid.UUID) -> None:
    """Queue a titling job in the caller's transaction. A job the note already has, failed
    ones included, starts afresh."""
    await session.execute(
        text(
            "INSERT INTO jobs (kind, note_id) VALUES (:kind, :note_id) "
            "ON CONFLICT (note_id, kind) DO UPDATE SET "
            "status = 'pending', attempts = 0, run_after = now(), last_error = NULL"
        ),
        {"kind": TITLE, "note_id": note_id},
    )


async def discard_jobs(session: AsyncSession, note_id: uuid.UUID) -> None:
    """Drop a note's jobs in the caller's transaction: done, or no longer wanted."""
    await session.execute(text("DELETE FROM jobs WHERE note_id = :id"), {"id": note_id})


class JobQueue:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def discard(self, note_id: uuid.UUID) -> None:
        async with self._sessions.begin() as session:
            await discard_jobs(session, note_id)

    async def claim(self) -> Job | None:
        """Take the oldest due job and lease it. The attempt is counted now, so a job that
        kills its process is bounded like any other."""
        async with self._sessions.begin() as session:
            # A job that used its last attempt and was never heard of again.
            await session.execute(
                text(
                    "UPDATE jobs SET status = 'failed', "
                    "last_error = coalesce(last_error, 'abandoned mid-run') "
                    "WHERE status = 'pending' AND attempts >= :max AND run_after <= now()"
                ),
                {"max": MAX_ATTEMPTS},
            )
            row = (
                await session.execute(
                    text(
                        "UPDATE jobs SET attempts = attempts + 1, run_after = now() + :lease "
                        "WHERE id = (SELECT id FROM jobs "
                        "WHERE status = 'pending' AND run_after <= now() "
                        "ORDER BY run_after, id FOR UPDATE SKIP LOCKED LIMIT 1) "
                        "RETURNING id, note_id, attempts"
                    ),
                    {"lease": LEASE},
                )
            ).one_or_none()
        return None if row is None else Job(row.id, row.note_id, row.attempts)

    async def fail(self, job: Job, error: str) -> None:
        """Schedule a retry, or give up after the last attempt. Does nothing if the job was
        queued again while it ran."""
        given_up = job.attempts >= MAX_ATTEMPTS
        delay = timedelta() if given_up else BACKOFF[job.attempts - 1]
        async with self._sessions.begin() as session:
            await session.execute(
                text(
                    "UPDATE jobs SET status = :status, run_after = now() + :delay, "
                    "last_error = :error WHERE id = :id AND attempts = :attempts"
                ),
                {
                    "status": "failed" if given_up else "pending",
                    "delay": delay,
                    "error": error,
                    "id": job.id,
                    "attempts": job.attempts,
                },
            )

    async def release(self, job: Job) -> None:
        """Make a job due again at once without counting the attempt."""
        async with self._sessions.begin() as session:
            await session.execute(
                text(
                    "UPDATE jobs SET attempts = attempts - 1, run_after = now() "
                    "WHERE id = :id AND attempts = :attempts"
                ),
                {"id": job.id, "attempts": job.attempts},
            )

    async def seconds_until_next(self) -> float | None:
        """How long until a pending job is due (0 if one is), or None if there is none."""
        async with self._sessions() as session:
            seconds = await session.scalar(
                text(
                    "SELECT extract(epoch FROM min(run_after) - now()) "
                    "FROM jobs WHERE status = 'pending'"
                )
            )
        return None if seconds is None else max(float(seconds), 0.0)

    async def retry_failed(self) -> int:
        async with self._sessions.begin() as session:
            rows = await session.execute(
                text(
                    "UPDATE jobs SET status = 'pending', attempts = 0, run_after = now() "
                    "WHERE status = 'failed' RETURNING id"
                )
            )
            return len(rows.all())

    async def counts(self) -> dict[str, int]:
        """How many jobs are pending and how many failed."""
        async with self._sessions() as session:
            rows = await session.execute(text("SELECT status, count(*) FROM jobs GROUP BY status"))
            found = {status: count for status, count in rows}
        return {"pending": found.get("pending", 0), "failed": found.get("failed", 0)}


class Worker:
    def __init__(self, queue: JobQueue, handler: Handler) -> None:
        self._queue = queue
        self._handler = handler
        self._wake = asyncio.Event()

    def signal(self) -> None:
        """A job was queued in this process."""
        self._wake.set()

    async def drain(self, on_job: Callable[[Job, Outcome], None] | None = None) -> None:
        """Run every job that is due, one at a time. A failure is recorded and does not
        stop the others."""
        while (job := await self._queue.claim()) is not None:
            try:
                outcome = await self._handler(job)
                if outcome is Outcome.STALE:
                    await self._queue.release(job)
            except Exception as exc:  # anything a job raises is a failed attempt
                log.warning("job %s for note %s failed: %s", job.id, job.note_id, exc)
                await self._queue.fail(job, str(exc))
                outcome = Outcome.FAILED
            if on_job:
                on_job(job, outcome)

    async def run(self) -> None:
        """Work the queue until cancelled. A job cancelled mid-run comes back after its
        lease."""
        while True:
            # Cleared before draining, so a signal that arrives meanwhile is not lost.
            self._wake.clear()
            try:
                await self.drain()
                delay = await self._queue.seconds_until_next()
            except Exception:
                log.exception("the job queue is unreachable")
                delay = _UNREACHABLE_RETRY_SECONDS
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), delay)
