---
created: 2026-11-11T21:45:00+01:00
tags: [engineering, postgres]
---
# Exclusion constraints for bookings

What would have saved the Lumen Health take-home:

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE bookings ADD CONSTRAINT no_overlap
EXCLUDE USING gist (practitioner_id WITH =, slot WITH &&)
WHERE (cancelled_at IS NULL);
```

- `slot` is a `tstzrange`. `&&` means "overlaps".
- Two concurrent inserts for the same practitioner and an overlapping slot: one succeeds, the other fails with SQLSTATE 23P01.
- No locking code in the application at all.
