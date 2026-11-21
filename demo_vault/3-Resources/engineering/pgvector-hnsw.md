---
created: 2026-10-18T17:20:00+02:00
tags: [engineering, postgres, search]
---
# pgvector: HNSW indexes

- `m`: links per node, default 16. Higher means better recall and a bigger index.
- `ef_construction`: candidate list while building, default 64.
- `hnsw.ef_search`: candidate list at query time, default 40. Set it per transaction with `SET LOCAL`.

Watch out with filters: the index returns its nearest candidates first and the `WHERE` clause is applied after, so a selective filter can return fewer rows than the `LIMIT`. Version 0.8 added iterative index scans (`hnsw.iterative_scan`) to keep searching until enough rows pass the filter.

For small filtered sets, an exact scan is simpler and always correct.
