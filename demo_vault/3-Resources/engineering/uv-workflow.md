---
created: 2026-03-30T19:20:00+02:00
tags: [engineering, python]
---
# uv workflow

- `uv init`, then `uv add fastapi` and `uv add --dev pytest`.
- `uv run pytest` runs inside the project environment, no activation needed.
- `uv sync --locked` in CI fails if the lock file is out of date.
- `uv python pin 3.12` writes `.python-version`.

Replaced pip, pip-tools and pyenv in Pantry in one afternoon.
