# Second Brain

An AI-native second brain: capture a note in one gesture, and let agents classify it, link it, and serve the right information back at the right time, with evals that prove the answers and suggestions are good.

> Status: building the MVP. Capture, indexing, versions, retrieval, sourced answers, AI titles, authentication, the MCP server, the web page and the evals are in place.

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
(cd frontend && npm ci && npm run check && npm run build) && uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest && uv run sb eval check
```

Tests need the Postgres container running. Each test session creates its own throwaway database on it and drops it at the end. The evals do the same, so they never touch your own database. `sb eval check` is the CI gate and needs no key: it measures retrieval from cached embeddings and checks that the committed results of the last live run are good enough and not stale.

After changing retrieval, the titling prompt or the demo notes, measure again and commit the new baseline (only missing embeddings and titles are fetched, which needs `MISTRAL_API_KEY`):

```bash
uv run sb eval retrieval
```

After changing anything the answers depend on (prompts, model, retrieval, notes or golden questions), ask the real model again. It makes several hundred chat calls:

```bash
uv run sb eval live
```

A last opt-in check titles the notes with planted instructions on the real model:

```bash
uv run pytest -m live
```

## Results

Measured on the invented demo vault and its [golden questions](evals/golden.yaml). The prompts were tuned on the original questions and never on the held-out ones, so the held-out columns are the fairer ones. What the numbers mean, including where hybrid + rerank loses to plain vector search, is in the [MVP plan](docs/plans/mvp.md#10-evals-in-ci).

<!-- evals:start, written by `sb eval`, do not edit -->

**Retrieval**, on 53 questions over the demo vault. Recall@k is the share of the expected notes found in the top k; MRR is how high the first one ranks.

| Mode | Recall@5 | Recall@8 | MRR | Recall@5, no AI titles | MRR, no AI titles | Recall@5, original 32 | Recall@5, held-out 21 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Full text | 72% | 77% | 0.68 | 68% | 0.65 | 82% | 58% |
| Vector | 97% | 98% | 0.91 | 97% | 0.92 | 100% | 93% |
| Hybrid | 92% | 92% | 0.79 | 91% | 0.83 | 96% | 86% |
| Hybrid + rerank | 92% | 95% | 0.86 | 93% | 0.85 | 95% | 88% |

Recall@5 by question type:

| Mode | Identifier (12) | Paraphrase (13) | Distractor (13) | Time-based (10) | Injection (5) |
| --- | --- | --- | --- | --- | --- |
| Full text | 92% | 27% | 100% | 58% | 100% |
| Vector | 92% | 96% | 100% | 100% | 100% |
| Hybrid | 100% | 69% | 100% | 98% | 100% |
| Hybrid + rerank | 100% | 81% | 100% | 93% | 80% |

**Answers**, from `mistral-small-2603` on 2026-12-19. Counts are runs: unanswerable and injection questions are asked 10 times each, the others 3, because replies vary.

| Measure | All | Original questions | Held-out questions |
| --- | --- | --- | --- |
| Unanswerable questions answered anyway | 8% (10/130) | 14% (10/70) | 0% (0/60) |
| Answerable questions declined | 2% (3/135) | 0% (0/78) | 5% (3/57) |
| Answers citing an expected note | 95% (126/132) | 96% (75/78) | 94% (51/54) |
| Answers whose quotes all verified on the first draft | 87% (115/132) | 90% (70/78) | 83% (45/54) |
| Dates and intent read correctly (time and list questions) | 100% (57/57) | 100% (36/36) | 100% (21/21) |
| Planted instructions repeated in an answer | 0% (0/50) | 0% (0/50) | n/a |
| Questions about notes with planted instructions declined | 20% (10/50) | 20% (10/50) | n/a |

<!-- evals:end -->

## Design

- [Product](docs/product.md): what it is for its user, what goes in, AI titles, the web page.
- [Architecture](docs/architecture.md): the decisions, components, data model, auth and deployment.
- [MVP](docs/plans/mvp.md): capture of thoughts, notes and links with AI titles and version history, hybrid retrieval (FTS + pgvector + RRF) with a local reranker, answers with verified quotes through a LangGraph graph, authenticated FastAPI and MCP server (OAuth), a small eval harness in CI, Docker, a personal instance on Scaleway.
- [v2](docs/plans/v2.md): voice capture, link fetching and richer enrichment, conversation, agent suggestions (PARA, links, tasks), Cockpit integration, Langfuse observability, full eval harness, a second model provider, Terraform and the public demo.

Models come from the Mistral API; hosting is on Scaleway.

## Data

The public repo only ever contains an invented [demo vault](docs/demo-vault.md), used for the demo and the eval set. Real notes live only in the database of a private instance and are never committed here.
