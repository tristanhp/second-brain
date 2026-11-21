---
created: 2025-12-03T10:15:00+01:00
updated: 2026-04-30T17:20:00+02:00
tags: [halvard, waypoint]
---
# Waypoint: overview

Waypoint extracts the route optimizer from the Dispatch monolith into its own service.

## Why

The optimizer runs inside Dispatch, so a slow solve blocks dispatch creation for every carrier. Deploys of Dispatch also restart every running solve.

## Shape

- Dispatch publishes `route.requested` events to Kafka.
- Waypoint consumes them, solves, and writes the routes to its own Postgres database.
- Dispatch reads the results through an API.

## Milestones

- December: kickoff.
- February: shadow mode, both optimizers run and results are compared.
- April: cutover. Done on 21 April.
