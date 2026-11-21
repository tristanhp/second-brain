---
created: 2026-02-26T21:30:00+01:00
tags: [engineering, distributed-systems]
---
# Idempotency keys

The client generates a key per logical operation and sends it with every attempt.

Server side:

1. Insert the key with a hash of the request, inside the same transaction as the work.
2. A unique constraint makes the second insert fail. Then return the stored response instead of doing the work again.
3. If the same key arrives with a different request body, reject it with 422.
4. Expire keys after a window that covers every realistic retry, usually 24 hours.

The mistake to avoid: generating the key per attempt instead of per operation. That is exactly INC-2304.
