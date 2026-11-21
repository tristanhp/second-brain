---
created: 2026-01-25T17:00:00+01:00
tags: [book, engineering]
---
# Designing Data-Intensive Applications

Notes from rereading Martin Kleppmann's book.

- Chapter 5, replication: replication lag shows up as read-your-writes and monotonic read problems.
- Chapter 7, transactions: snapshot isolation does not prevent write skew. Serializable or explicit locks do.
- Chapter 11, stream processing: exactly-once is really "effectively once": at-least-once delivery plus idempotent processing.

The chapter 11 point is the whole lesson of INC-2291, a month before it happened.
