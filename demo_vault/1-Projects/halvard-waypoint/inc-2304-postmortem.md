---
created: 2026-03-17T11:05:00+01:00
tags: [halvard, incident]
---
# INC-2304 postmortem: duplicate dispatch orders from the driver app

## Impact

On 16 March during the morning peak, 57 dispatch orders were created twice.

## Root cause

The driver app (version 5.12) times out after 3 seconds and retries. Under peak load the p99 of dispatch creation was 4.2 seconds, so many first requests succeeded after the app had already given up. The retry did not send the original idempotency key: version 5.12 generated a new key for each attempt.

## What we changed

- The API now rejects dispatch creation without an `Idempotency-Key` header.
- The app reuses the same key across retries (version 5.13).
- The client timeout is now 8 seconds.

Not related to Kafka this time, even though the symptom looks like INC-2291.
