---
created: 2026-01-21T16:00:00+01:00
tags: [halvard, waypoint]
---
# Router configuration

The settings that matter in Waypoint's router:

| Setting | Value | Why |
|---|---|---|
| `ROUTER_MAX_STOPS_PER_LEG` | 38 | Solver time grows much faster than linearly. Above 38 stops the p99 solve goes over 2 seconds. |
| `ROUTER_SOLVER_TIMEOUT_MS` | 1800 | Return the best route found so far instead of failing. |
| `ROUTER_SHADOW_SAMPLE_RATE` | 0.2 | Share of requests also sent to the legacy optimizer in shadow mode. |

Legs longer than 38 stops are split at the depot nearest to the middle stop.
