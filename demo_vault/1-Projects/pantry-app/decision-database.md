---
created: 2026-03-14T15:30:00+01:00
tags: [pantry, postgres, decision]
---
# Decision: Postgres instead of SQLite

Context: I started on SQLite for simplicity.

Decision: move to Postgres now, before there is data to migrate.

Reasons:

- Shared lists mean several people writing at once. SQLite serialises all writes.
- I want full-text search on recipes, and JSONB for imported recipe metadata.
- The jobs I do professionally are in Postgres, so I learn something useful.

Cost: one more container to run, and slower tests. Accepted.
