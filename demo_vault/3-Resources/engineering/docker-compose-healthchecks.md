---
created: 2026-04-18T15:40:00+02:00
tags: [engineering]
---
# Docker compose healthchecks

- `depends_on` with `condition: service_healthy` waits for the healthcheck, not just for the container to start.
- For Postgres: `pg_isready -U <user> -d <db>`, every 5 seconds.
- A migration service with `restart: "no"`, and the app depending on it with `condition: service_completed_successfully`.

Without this, the app starts before Postgres accepts connections and crashes on the first query.
