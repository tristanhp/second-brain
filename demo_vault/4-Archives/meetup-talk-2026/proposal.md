---
created: 2026-07-12T18:00:00+02:00
tags: [meetup, postgres]
---
# Talk proposal: Paris Py meetup

Title: "Postgres is enough: job queues with SKIP LOCKED".

Abstract: most teams add a message broker for background jobs. For many of them, a table and one SQL clause do the job, with transactional guarantees a broker cannot give. Live demo of two workers racing for jobs, with and without SKIP LOCKED.

Accepted for the meetup on 24 September.
