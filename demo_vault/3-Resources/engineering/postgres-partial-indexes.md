---
created: 2026-06-11T09:30:00+02:00
tags: [engineering, postgres]
---
# Partial indexes

An index with a `WHERE` clause only contains the rows that match it.

```sql
CREATE INDEX CONCURRENTLY routes_active_by_carrier
ON routes (carrier_id, created_at DESC)
WHERE status = 'active';
```

- Much smaller when the condition matches a small share of rows.
- The planner uses it only if the query's condition implies the index condition.
- Good fit for soft deletes: `WHERE deleted_at IS NULL`.
