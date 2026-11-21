---
created: 2026-01-12T10:40:00+01:00
updated: 2026-02-27T18:05:00+01:00
tags: [halvard, waypoint]
---
# HAL-4127: idempotent dispatch creation

Ticket HAL-4127: make dispatch creation idempotent.

Acceptance criteria:

1. A unique constraint on `(carrier_id, idempotency_key)`.
2. A replayed request returns the original dispatch, with HTTP 200, not 201.
3. Keys are kept for 24 hours, then purged by a nightly job.
4. The Kafka consumer commits its offset only after the database write.

Status: done on 27 February. It was deprioritised in January and only shipped after INC-2291 showed why it mattered.
