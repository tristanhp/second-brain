---
created: 2026-10-30T21:10:00+01:00
tags: [engineering, distributed-systems]
---
# The outbox pattern

Problem: write to the database and publish an event, without losing either if the process dies between the two.

1. In the same transaction as the business write, insert the event into an `outbox` table.
2. A relay reads unpublished outbox rows, publishes them, and marks them sent.
3. Consumers must handle duplicates, since the relay can publish twice after a crash.

Same idea as the Postgres job queue: let the database transaction be the single source of truth.
