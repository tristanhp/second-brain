---
created: 2026-09-02T20:30:00+02:00
tags: [engineering]
---
# HTTP caching

- `Cache-Control: max-age=60` lets any cache reuse the response for 60 seconds.
- `private` keeps it out of shared caches. Use it for anything per-user.
- `ETag` plus `If-None-Match` lets the client revalidate and get a 304 with no body.
- `no-store` for anything sensitive.

For static assets, put a hash in the filename and cache for a year with `immutable`.
