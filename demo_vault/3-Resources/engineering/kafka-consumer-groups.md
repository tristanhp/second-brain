---
created: 2026-02-25T20:45:00+01:00
tags: [engineering, kafka]
---
# Kafka consumer groups and offsets

- Each partition belongs to exactly one consumer in a group at a time.
- When a consumer joins or leaves, the group rebalances and partitions move to other members.
- The new owner resumes from the last committed offset. Everything after it is delivered again, even if the previous owner had already handled it.

So delivery is at-least-once unless the processing and the offset commit are atomic. In practice: commit after the side effect, and make the side effect safe to repeat.

`enable.auto.commit=true` commits on a timer, which can commit messages that were never processed, or not commit ones that were.
