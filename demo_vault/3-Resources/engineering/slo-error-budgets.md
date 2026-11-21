---
created: 2026-07-01T21:00:00+02:00
tags: [engineering, observability]
---
# SLOs and error budgets

- SLO: a target for a user-facing measure, for example 99.5% of dispatch creations succeed in under 2 seconds over 28 days.
- Error budget: what the target allows to fail. At 99.5%, that is 0.5% of requests.
- While budget remains, ship. When it is spent, reliability work comes first.

Alert on the burn rate, not on single errors: page when the budget would be gone in two days at the current rate.
