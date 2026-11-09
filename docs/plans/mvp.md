# MVP plan

## Goal

One vertical slice, end to end:

**Capture text/markdown → hybrid retrieval (FTS + pgvector + RRF) → sourced answers through a LangGraph graph → MCP server + FastAPI → small eval harness in CI → Docker.**

Everything is in English, including the demo vault.

## Out of scope (see [v2](v2.md))

Voice capture, PARA classification, link suggestions, task creation, Cockpit, reranker, Langfuse, cloud deployment, local models through Ollama, mixed French/English content.

## Stack

| Layer | Choice |
|---|---|
| Language and tooling | Python 3.12, `uv`, ruff, pytest |
| API | FastAPI + Pydantic v2 |
| Storage | One Postgres with full-text search (`tsvector`) and `pgvector` |
| Retrieval | FTS, vector, and RRF fusion as three switchable modes |
| Answering | LangGraph |
| Models | A provider interface for chat and embeddings; **provider not chosen yet** |
| MCP | Python MCP SDK, thin wrapper over the same services as the API |
| Web UI | One plain page served by FastAPI |
| Packaging | Dockerfile + docker-compose (app + Postgres) |
| CI | GitHub Actions: lint, tests, retrieval eval gate |

## Design rules

1. **Notes are data, never instructions.** Note content is delimited as untrusted in every prompt. The answering graph can only return a structured answer; it has no tools that act on the outside world.
2. **Private notes stay out of this repo.** The repo holds the engine and an invented demo vault. A real vault is a path in config pointing outside the repo.
3. **Mocks only at the boundaries.** Tests run against a real Postgres. Only the chat and embedding calls are faked.
4. **Provider-agnostic from day one.** No provider SDK is imported outside the provider module, so choosing or changing the provider touches one place.

## Open decision: model provider

No API key yet. Until one is chosen, everything is built and tested against fake chat and embedding implementations.

What the choice affects:

- **Embedding dimension**, which fixes the `vector(n)` column size. The migration takes it from config, and changing provider means re-embedding the vault.
- **Structured output support**, needed for the cited-answer schema.
- **Cost of the benchmark**, since the vault and golden questions are embedded once and cached.

Candidates to compare: Mistral API (sovereignty angle from the pitch), a local model through Ollama, others. The first real benchmark numbers wait on this decision; nothing else does.

## Steps

### 1. Skeleton

- `uv` project, `src/second_brain/` layout, ruff, pytest.
- FastAPI app with a health endpoint.
- docker-compose with the app and Postgres + pgvector.
- GitHub Actions running lint and tests.

Done when: `docker compose up` serves the health endpoint and CI is green.

### 2. Demo vault

- About 150–200 invented English markdown notes, organised by PARA (Projects, Areas, Resources, Archives).
- Deliberate hard cases so the benchmark can discriminate:
  - exact identifiers, codes and rare names (where FTS should win),
  - paraphrased questions with no shared vocabulary (where vectors should win),
  - near-duplicate notes that act as distractors,
  - a few notes containing prompt-injection attempts.

Done when: the vault is committed under `demo_vault/` and loads with one command.

### 3. Capture and indexing

- `POST /notes` accepts plain text or markdown, with optional title and tags.
- Chunking by markdown headings with a size cap.
- Each chunk row carries its text, a `tsvector` column and an embedding column.
- Re-capturing an unchanged note is a no-op (content hash).

Done when: the demo vault can be ingested through the API and every chunk has both indexes populated.

### 4. Retrieval

- One `search(query, mode, k)` function with modes `fts`, `vector` and `hybrid`.
- Hybrid is Reciprocal Rank Fusion over the two ranked lists.
- `GET /search` exposes it, returning chunks with their note and scores.

Done when: the three modes return ranked results on the demo vault and are covered by tests against a real Postgres.

### 5. Sourced answers

A small LangGraph graph:

1. **retrieve**: hybrid search for the question.
2. **generate**: produce a Pydantic answer with a list of citations (chunk ids).
3. **validate**: every citation must be one of the retrieved chunks. On failure, retry generation once.
4. **fallback**: if still invalid or nothing relevant was retrieved, answer "not found in the notes".

Exposed as `POST /ask`.

Done when: answers always carry valid citations or the explicit fallback, including for the injection notes.

### 6. MCP server

Tools: `search`, `ask`, `capture`, `get_note`. They call the same service layer as the API, with no logic of their own.

Done when: Claude can connect to the server and answer a question from the demo vault with sources.

### 7. Minimal web UI

One page: a capture box, an ask box, and answers with clickable sources. No build step.

Done when: capture and ask both work from the browser.

### 8. Evals in CI

- A golden set of about 40–60 questions, each with the notes that should be retrieved, tagged by type (identifier, paraphrase, distractor).
- Metrics: Recall@k and MRR, reported per retrieval mode and per question type.
- Embeddings for the vault and the golden questions are cached in the repo by content hash, so CI needs no API key and the result is deterministic.
- CI fails if hybrid Recall@5 drops below a threshold set from the first real run.
- Answer-quality checks that need a live model run on demand, not on every pull request.

Done when: a pull request that degrades retrieval fails CI, and the README shows the table of results per mode.

## Order and dependencies

Steps 1–4 and 6–7 need no provider and can be completed against fakes. Step 5 needs a chat model for real answers, and step 8 needs real embeddings for meaningful numbers, so both are built against fakes first and finalised once the provider is chosen.
