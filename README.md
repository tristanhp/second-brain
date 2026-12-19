# Second Brain

An AI-native second brain: capture a note in one gesture, and let agents classify it, link it, and serve the right information back at the right time, with evals that prove the answers and suggestions are good.

> Status: building the MVP. Capture, indexing, versions, retrieval, sourced answers AI titles, authentication, the MCP server and the web page are in place.

## Development

Requires [uv](https://docs.astral.sh/uv/) and Docker.

Run everything (Postgres, migrations, app) in containers:

```bash
docker compose up --build
```

The web page is at http://127.0.0.1:8000/ (set a password first, below) and the health check at http://127.0.0.1:8000/health.

The page is built in the image. On the host, build it once (needs Node 22):

```bash
cd frontend && npm ci && npm run build
```

Or run only Postgres in a container and the app on the host, with reload. First fetch the reranker model once (about 24 MB, pinned by checksum; the tests need it too):

```bash
uv run sb fetch-reranker
```

```bash
docker compose up -d db
```

```bash
uv run alembic upgrade head
```

```bash
uv run uvicorn second_brain.main:app --reload
```

Capture needs an embedding key. Put `MISTRAL_API_KEY` in `.env`, or set `EMBEDDER=fake` to work offline with deterministic fake vectors (fine for trying the API, useless for real search). Then import the demo vault, or any markdown folder, with one command:

```bash
uv run sb import demo_vault
```

Re-running it is safe: unchanged files are skipped and changed ones become new versions.

Every note also gets an AI title, written in the background. The import does this itself after saving the notes (`--no-titles` leaves them queued), which needs the same key; offline, set `CHAT=fake`. To run what is queued, or to retry titles that were given up on:

```bash
uv run sb run-jobs --retry-failed
```

Every route needs a login. Set a password and a signing secret in `.env` (`.env.example` shows how; `COOKIE_SECURE=false` for plain-http development):

```bash
uv run sb set-password
```

Scripts use an API token, read-only unless you add `--write`, shown once:

```bash
uv run sb token create my-script --write --expires-in 90d
curl localhost:8000/notes -H 'Authorization: Bearer sb_...'
```

`sb token list` and `sb token revoke my-script` manage them, and `sb logout-everywhere` ends every web session.

Search it, with the modes `fts`, `vector`, `hybrid` and `hybrid%2Brerank` (the default), and optional `from`, `to` and `tags`:

```bash
curl 'http://127.0.0.1:8000/search?q=boiler+error+F28'
```

Ask it a question. You get statements, each with a quote that was checked against its source note. Send `Accept: text/event-stream` to watch the progress, and set `"analyze": true` to let a model read dates out of the question ("last week"). `CHAT=fake` answers offline by quoting the top source:

```bash
curl -s localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question": "What does error F28 mean on the Calora ZX-24?"}'
```

Checks, as run in CI:

```bash
(cd frontend && npm ci && npm run check && npm run build) && uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest
```

Tests need the Postgres container running. Each test session creates its own throwaway database on it and drops it at the end. A separate check runs the answering graph against the real Mistral models on the demo vault; it costs a few cents, so it is opt-in:

```bash
uv run pytest -m live
```

## Design

- [Product](docs/product.md): what it is for its user, what goes in, AI titles, the web page.
- [Architecture](docs/architecture.md): the decisions, components, data model, auth and deployment.
- [MVP](docs/plans/mvp.md): capture of thoughts, notes and links with AI titles and version history, hybrid retrieval (FTS + pgvector + RRF) with a local reranker, answers with verified quotes through a LangGraph graph, authenticated FastAPI and MCP server (OAuth), a small eval harness in CI, Docker, a personal instance on Scaleway.
- [v2](docs/plans/v2.md): voice capture, link fetching and richer enrichment, conversation, agent suggestions (PARA, links, tasks), Cockpit integration, Langfuse observability, full eval harness, a second model provider, Terraform and the public demo.

Models come from the Mistral API; hosting is on Scaleway.

## Data

The public repo only ever contains an invented [demo vault](docs/demo-vault.md), used for the demo and the eval set. Real notes live only in the database of a private instance and are never committed here.
