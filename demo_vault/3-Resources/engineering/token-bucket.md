---
created: 2026-05-25T18:40:00+02:00
tags: [engineering]
---
# Token bucket rate limiting

- A bucket holds up to N tokens and refills at R tokens per second.
- Each request takes a token. No token: reject with 429 and a `Retry-After` header.
- Bursts up to N are allowed, the long-run rate is R.

To implement without a timer: store the token count and the last refill time, and compute the refill lazily on each request. In Postgres, one row per key and an `UPDATE ... RETURNING` is enough at low volume.
