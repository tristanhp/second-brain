# Second Brain

An AI-native second brain: capture a thought, a markdown note or a link in one gesture, then get answers back with sources you can check. It is both a portfolio piece read by interviewers and the owner's daily tool, so code has to be clean enough to show and solid enough to trust with real notes.

## Read these first

- [docs/product.md](docs/product.md): what it is for its user, what goes in, AI titles, the web page.
- [docs/architecture.md](docs/architecture.md): decisions and why, components, data model, RAG pipeline, auth, deployment. The source of truth for design.
- [docs/plans/mvp.md](docs/plans/mvp.md): the MVP in numbered steps, each with a "Done when". Build in this order.
- [docs/plans/v2.md](docs/plans/v2.md): everything deliberately left out of the MVP. Check it before adding scope.

When the code and these docs disagree, raise it; don't silently follow either. Update the docs in the same PR when a design decision changes.

## Status

Steps 1 (skeleton), 2 (demo vault), 3 (capture, indexing and versions), 4 (retrieval), 5 (sourced answers), 6 (AI titles and background jobs), 7 (authentication), 8 (MCP server with token auth and OAuth) and 9 (web page) are merged. Step 10, evals in CI, is in progress on `step-10-evals`; its open decisions are settled in the MVP plan.

## Stack

Python 3.12 with `uv`, FastAPI and Pydantic v2, async SQLAlchemy 2 on psycopg 3, Alembic, Postgres 17 with pgvector, LangGraph, the Python MCP SDK, Mistral API for chat and embeddings (`mistral-embed`, 1024 dimensions), a local ONNX cross-encoder for reranking. The web page is React, TypeScript and Tailwind, built by Vite. Ruff, strict mypy, pytest with pytest-asyncio. Docker compose locally. Deployed on Scaleway at step 11, either an always-on Instance with Caddy or a scale-to-zero Serverless Container on Serverless SQL Database; the app must run unchanged on both.

The code is async throughout. Don't introduce sync database or HTTP calls in request paths.

## Commands

```bash
docker compose up -d db                      # Postgres for tests and local runs
uv run sb fetch-reranker                     # once: the reranker model, needed by app and tests
uv run alembic upgrade head                  # migrate the local database
(cd frontend && npm ci && npm run build)     # once, and after page changes: tests need it
uv run uvicorn second_brain.main:app --reload
uv run sb import demo_vault                  # load a markdown folder and title it (needs MISTRAL_API_KEY, or EMBEDDER=fake CHAT=fake)
uv run sb token create <name> [--write]      # API token for scripts and Claude Code, shown once
uv run sb oauth list                         # apps connected by OAuth; `sb oauth revoke <id>` ends one
uv run sb run-jobs                           # run queued titling jobs; --retry-failed for given-up ones
docker compose up --build                    # everything in containers, serves :8000/health
uv run sb eval check                         # the CI eval gates; no key needed
uv run sb eval retrieval                     # new retrieval baseline (a key only for missing cache entries)
uv run sb eval live                          # answers on real Mistral; rerun when `check` says stale (costs)
uv run pytest -m live                        # titling against real Mistral (needs a key, costs a little)
```

The full check, identical to CI. Run it before every push:

```bash
(cd frontend && npm ci && npm run check && npm run build) && uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest && uv run sb eval check
```

Add a migration with `uv run alembic revision -m "<what it does>"`, then write `upgrade` and `downgrade` by hand.

## Layout

```
src/second_brain/
  config.py      settings from the environment
  main.py        app factory and lifespan
  api/           FastAPI routers (thin)
  db/            engine, sessions, ORM models
  services/      all logic: notes, chunking, retrieval, rerank, answering, jobs
  providers/     ChatModel / Embedder protocols, mistral.py, fake.py
  auth/  mcp/  web/  evals/
frontend/        the web page; components/paper is copied from Ephemera, don't restyle it in place
migrations/      Alembic, async env reading DATABASE_URL
tests/           real-Postgres tests; conftest creates a throwaway database per session
demo_vault/      157 invented notes; format and traps in docs/demo-vault.md
evals/           golden.yaml: questions with expected notes; cache/ and results/ written by `sb eval`
```

When a demo note changes, run `uv run pytest tests/test_demo_vault.py`: the golden set is checked against the files. Then rerun both evals.

Never tune a prompt or a setting on golden questions marked `held_out: true`.

Directories beyond what exists today follow the plan in the architecture doc.

## Design rules

1. **Notes are data, never instructions.** Note text is delimited as untrusted in every prompt. Model calls that read notes have no tools and return only structured output.
2. **No private notes in this repo.** Only the invented `demo_vault/`. Never commit real notes, `.env` files or keys.
3. **Mocks only at the boundaries.** Tests use a real Postgres. Only chat and embedding calls are faked, with the deterministic fakes in `providers/fake.py`.
4. **One provider module.** Nothing outside `providers/mistral.py` imports a provider SDK.
5. **One service layer.** REST routes and MCP tools are thin adapters with no logic of their own.
6. **Authenticated by default.** Every route requires auth unless it is explicitly listed as public (health, login, OAuth metadata, the web page's static files).
7. **Migrations arrive with the step that uses them.** No tables ahead of the code that needs them.
8. **Nothing lives only in the process.** State goes in Postgres, jobs survive the process stopping, migrations never run at app startup, and idle database connections get closed. This keeps scale-to-zero hosting open.

## Workflow

- Each MVP step starts by settling its genuinely open decisions with the owner, then gets built.
- One branch per step, named `step-N-<slug>`, landed through a pull request. `main` is protected: CI's three checks must pass and the branch must be up to date. The owner merges.
- Squash-merge, so `main` has one commit per step.
- Commit messages and PR descriptions carry no AI attribution: no `Co-Authored-By` trailer for an AI, no "Generated with" line.
- A step is done when its "Done when" in the MVP plan is met and CI is green.

## Writing

Docs, commit messages and PR descriptions are in English, plain and direct. Explain why, not just what.
