---
created: 2026-06-10T14:45:00+02:00
tags: [halvard, waypoint, postgres]
---
# Waypoint: slow route lookups

The carrier route history page was taking 3 to 4 seconds.

`EXPLAIN ANALYZE` showed a sequential scan on `routes` filtered by `carrier_id` and sorted by `created_at`. Fix: an index on `(carrier_id, created_at DESC)`, created concurrently.

Since 95% of lookups only want routes that are still active, a partial index `WHERE status = 'active'` is a quarter of the size and just as fast for that page. Now 40 ms.
