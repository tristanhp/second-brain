---
created: 2026-10-28T19:05:00+01:00
tags: [job-search, interview, orbital-pay]
---
# Orbital Pay: system design round

Prompt: design a ledger for multi-currency wallets.

What went well:

- Append-only entries, every transfer as two balanced entries.
- Balances as a projection that can be rebuilt from entries.
- Idempotency keys on every write, and an outbox table so events and entries commit together.

What I missed: snapshotting the FX rate on the entry itself. I stored a rate id, and the interviewer showed that a corrected rate would silently rewrite history. Lesson: store the rate value used, not a reference to it.
