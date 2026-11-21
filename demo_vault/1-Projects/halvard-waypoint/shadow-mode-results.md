---
created: 2026-02-18T11:30:00+01:00
tags: [halvard, waypoint]
---
# Shadow mode results

Two weeks of shadow mode, 20% of requests sent to both optimizers.

- 97.8% of routes are identical.
- Most differences come from tie-breaking between stops at the same distance.
- When routes differ, Waypoint's route is cheaper on average: mean route cost is 1.4% lower.
- p99 solve time: 1.6 seconds for Waypoint, 3.1 seconds for the legacy optimizer.

Joris built the comparison dashboard. Go for cutover planning.
