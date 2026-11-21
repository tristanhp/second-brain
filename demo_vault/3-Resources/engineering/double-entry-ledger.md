---
created: 2026-10-16T22:00:00+02:00
tags: [engineering, interview]
---
# Double-entry ledgers

- Every movement of money is recorded as at least two entries whose amounts sum to zero: a debit on one account, a credit on another.
- Entries are never updated or deleted. A mistake is corrected by a reversing entry.
- An account's balance is the sum of its entries, so it can always be rebuilt.
- Multi-currency: each entry carries its currency, and conversions go through an FX account, with the rate stored on the entry.

Read for the Orbital Pay system design round.
