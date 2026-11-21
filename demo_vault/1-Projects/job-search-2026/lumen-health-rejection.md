---
created: 2026-11-10T09:02:00+01:00
tags: [job-search, lumen-health]
---
# Lumen Health: rejection

Email from Aurélie this morning. They are not moving forward.

Their feedback: clean code and good tests, but the booking flow allowed double booking under concurrent requests, and for them that is the core of the problem. Fair. I listed it as a known gap, but they wanted it solved.

Lesson: in a take-home, the concurrency case is the problem, not a stretch goal. In Postgres an exclusion constraint on the slot range would have done it in one line.
