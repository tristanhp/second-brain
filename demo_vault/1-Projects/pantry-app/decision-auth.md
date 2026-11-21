---
created: 2026-03-22T18:45:00+01:00
tags: [pantry, decision]
---
# Decision: magic links instead of passwords

- Users get a one-time sign-in link by email, valid for 15 minutes.
- The token is stored hashed, and marked used on first click.
- No password storage, no reset flow to build.

Downside: it depends on email delivery. Fine for a handful of testers.
