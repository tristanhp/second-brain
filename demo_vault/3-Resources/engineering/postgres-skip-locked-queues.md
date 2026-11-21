---
created: 2026-08-20T21:00:00+02:00
tags: [engineering, postgres]
---
# Job queues in Postgres with SKIP LOCKED

```sql
UPDATE jobs SET status = 'running', locked_until = now() + interval '5 minutes'
WHERE id = (
  SELECT id FROM jobs
  WHERE status = 'pending' AND run_after <= now()
  ORDER BY run_after
  FOR UPDATE SKIP LOCKED
  LIMIT 1
)
RETURNING *;
```

- `SKIP LOCKED` lets many workers claim different rows without waiting on each other.
- The job and the business write can commit in one transaction, which a separate broker cannot offer.
- Good up to a few thousand jobs per second. Beyond that, vacuum and index bloat on the jobs table become the problem.

This became the meetup talk.
