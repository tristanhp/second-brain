---
created: 2026-10-19T10:40:00+02:00
tags: [engineering, search]
---
# Reciprocal Rank Fusion

Combine several ranked lists without comparing their scores:

score(d) = Σ 1 / (k + rank of d in each list), with k = 60.

- Works when the scores are on different scales, like full-text rank and cosine distance.
- A document near the top of both lists beats one at the very top of only one list.
- k dampens the advantage of the first few positions. 60 is the value from the original paper, and rarely worth tuning.
