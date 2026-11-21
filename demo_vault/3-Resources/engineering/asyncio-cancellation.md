---
created: 2026-07-22T20:15:00+02:00
tags: [engineering, python]
---
# asyncio cancellation

- `task.cancel()` raises `CancelledError` inside the task at its next `await`.
- Catching `CancelledError` and not re-raising it swallows the cancellation. Only do that to clean up, then re-raise.
- `asyncio.timeout()` (3.11+) cancels the block and turns it into `TimeoutError` at the boundary.
- `TaskGroup` cancels the other tasks when one fails, and raises an `ExceptionGroup`.

Cleanup that must not be interrupted goes in `finally`, or behind `asyncio.shield()`.
