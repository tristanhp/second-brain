---
created: 2026-11-18T14:10:00+01:00
tags: [halvard, waypoint]
---
# HAL-4410 spike: multi-depot routes

Question: can the current solver handle routes that end at a different depot?

- The solver supports a distinct end node per vehicle. Only our wrapper assumes start equals end.
- Leg splitting at `ROUTER_MAX_STOPS_PER_LEG` has to pick the split depot differently.
- Estimate: three weeks, including tests on the two carriers who asked for it.
