---
created: 2026-10-14T18:20:00+02:00
tags: [job-search, interview, orbital-pay]
---
# Orbital Pay: technical screen

Interviewer: Mei Tanaka, senior engineer on Ledger Core.

1. Coding: merge overlapping booking intervals, then a variant with a per-room limit. Solved both, talked through the sort.
2. Design discussion: how would I make a "create payment" endpoint safe to retry? I described idempotency keys stored with the request hash, returning the first response on replay, and keeping keys for 24 hours like we do for HAL-4127.

She pushed on what happens if two requests with the same key arrive at the same time. Answer: unique constraint on the key, second insert fails, it waits and reads the stored response.

To read before the next round: double-entry bookkeeping basics.
