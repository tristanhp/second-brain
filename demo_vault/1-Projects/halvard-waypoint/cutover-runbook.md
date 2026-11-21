---
created: 2026-04-02T10:00:00+02:00
tags: [halvard, waypoint]
---
# Cutover runbook

1. Freeze Dispatch deploys for the day.
2. Set `ROUTER_SHADOW_SAMPLE_RATE` to 0 and drain the legacy optimizer queue.
3. Switch the feature flag `waypoint.primary` carrier by carrier, starting with the three smallest.
4. Watch duplicate-dispatch and solve-time dashboards for 30 minutes after each batch.
5. Rollback: flip `waypoint.primary` back. Waypoint keeps writing, so no data is lost.

Owner: me. SRE on call: Tomás.
