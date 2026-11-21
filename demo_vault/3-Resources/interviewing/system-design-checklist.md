---
created: 2026-10-24T16:00:00+02:00
tags: [job-search, interview]
---
# System design checklist

1. Clarify: users, scale, read/write ratio, consistency needs.
2. API first: endpoints, payloads, idempotency.
3. Data model, then storage choice.
4. The write path, then the read path.
5. Failure: retries, duplicates, partial failure, backpressure.
6. Operations: metrics, alerts, rollout, migrations.
7. Say out loud what I'm leaving out.

Talk numbers early: requests per second, data size per year.
