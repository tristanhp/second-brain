---
created: 2026-05-06T22:15:00+02:00
tags: [pantry, postgres]
---
# Error 40P01 on shared lists

Two testers ticking items on the same list got `ERROR: deadlock detected` (SQLSTATE 40P01).

Cause: the "tick all in this aisle" action updated rows in the order they appear on screen, while a single tick touched the counter row first. Two transactions locked the same rows in opposite orders.

Fix:

- Always lock in the same order: `SELECT ... FROM list_items WHERE ... ORDER BY id FOR UPDATE` before updating.
- Update the counter last, in every code path.

No deadlocks since.
