---
created: 2026-02-24T16:40:00+01:00
tags: [halvard, incident, waypoint]
---
# INC-2291 postmortem: duplicate dispatch orders

## Impact

On 23 February from 14:05 to 14:47, 312 dispatch orders were sent twice to 41 carriers. Some trucks were sent to the same pickup twice.

## Root cause

A deploy of Waypoint restarted its consumers. The Kafka consumer group rebalanced, and messages whose offsets had not been committed yet were delivered again to the new partition owners. Waypoint was not idempotent yet (HAL-4127 was still open), so every redelivered message created a new dispatch.

## What we changed

- Shipped HAL-4127: idempotency key with a unique constraint.
- The consumer commits its offset only after the database write.
- Deploys now drain consumers before stopping them.

## Lesson

At-least-once delivery is the default. Anything that consumes a queue must be safe to run twice.
