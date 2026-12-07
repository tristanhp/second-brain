# MVP plan

## Goal

One vertical slice, end to end, that its owner can use daily:

**Capture a thought, a markdown note or a link → an AI title added in the background → hybrid retrieval (FTS + pgvector + RRF) with a local reranker → answers with verified quotes through a LangGraph graph → authenticated FastAPI + MCP server → small eval harness in CI → Docker → a personal instance on Scaleway.**

Everything is in English, including the demo vault. What the product is for its user is in [product](../product.md); the shape of the system is in [architecture](../architecture.md).

## Out of scope (see [v2](v2.md))

Voice capture, fetching the content of links, AI summaries and auto-tags, PARA classification, link suggestions, task creation, Cockpit, multi-turn conversation, a multilingual reranker, Langfuse, the public demo deployment, Terraform, a second model provider, mixed French/English content.

## Stack

| Layer | Choice |
|---|---|
| Language and tooling | Python 3.12, `uv`, ruff, pytest |
| API | FastAPI + Pydantic v2 |
| Storage | One Postgres with full-text search (`tsvector`) and `pgvector`. Postgres is the source of truth. |
| Database access | SQLAlchemy 2 + Alembic; hand-written SQL for retrieval |
| Retrieval | FTS, vector, RRF fusion, and fusion + rerank as four switchable modes |
| Reranker | A small cross-encoder run locally through ONNX; no API call |
| Answering | LangGraph; statements with citations and verified quotes |
| Models | Mistral API: a small-tier chat model and `mistral-embed` (1024 dimensions), behind a provider interface |
| Auth | Owner password login, API tokens, OAuth for MCP |
| MCP | Python MCP SDK, streamable HTTP, mounted in the FastAPI app |
| Background work | A Postgres job table worked by a loop in the app process, with leases so no job is lost if the process stops |
| Web UI | One plain page served by FastAPI, phone first, installable |
| Packaging | Dockerfile + docker-compose (app + Postgres; Caddy if always-on) |
| Hosting | Scaleway: an always-on Instance or scale-to-zero serverless, chosen at step 11 |
| CI | GitHub Actions: lint, tests, retrieval eval gate |

## Design rules

1. **Notes are data, never instructions.** Note content is delimited as untrusted in every prompt. The answering graph can only return a structured answer; it has no tools that act on the outside world.
2. **Private notes stay out of this repo.** The repo holds the engine and an invented demo vault. Real notes live only in the personal instance's database.
3. **Mocks only at the boundaries.** Tests run against a real Postgres. Only the chat and embedding calls are faked.
4. **Provider-agnostic from day one.** No provider SDK is imported outside the provider module, so changing the provider touches one place.
5. **One service layer.** The REST API and the MCP server are thin adapters with no logic of their own.
6. **Authenticated by default.** Every route requires auth unless explicitly listed as public.

## Before real numbers

A Mistral account with prepaid credits and an API key. Until then everything is built and tested against the fake chat and embedding implementations. Two facts to confirm when the key exists: the `mistral-embed` dimension (the `vector(n)` column size) and Mistral's data-retention terms.

## Steps

### 1. Skeleton

- `uv` project, `src/second_brain/` layout, ruff, pytest.
- FastAPI app with a health endpoint; settings from the environment.
- docker-compose with the app and Postgres + pgvector.
- Alembic wired up, with the first migration creating the schema.
- GitHub Actions running lint and tests against a Postgres service.

Done when: `docker compose up` serves the health endpoint and CI is green.

### 2. Demo vault

- About 150–200 invented English markdown notes from one fictional owner's year, organised by PARA (Projects, Areas, Resources, Archives) plus an inbox.
- Metadata in optional YAML frontmatter, the same format the importer reads from real notes.
- Deliberate hard cases so the benchmark can discriminate:
  - exact identifiers, codes and rare names (where FTS should win),
  - paraphrased questions with no shared vocabulary (where vectors should win),
  - near-duplicate notes that act as distractors,
  - a few notes containing prompt-injection attempts,
  - untitled quick thoughts and link notes, so AI titles have something to prove.
- A seeded golden set of questions written alongside the traps, with "today" fixed at 2026-11-20.
- A test that checks every note's format and the golden set against the files.

Done when: the vault and the golden set are committed under `demo_vault/` and `evals/`, and the test passes in CI.

### 3. Capture, indexing and versions

- `POST /notes` accepts plain text or markdown, with optional title and tags, or an uploaded `.md` file. Nothing but the content is required.
- Three kinds: `thought`, `note` and `link`. A capture that is a URL, with or without a comment, is stored as a link note; the page is not fetched. Without an explicit kind, a text with no markdown heading and under about 280 characters is a thought, and anything else is a note.
- With no human title, the note is indexed under its first line until its AI title arrives (step 6).
- Chunking by markdown headings with a size cap of about 400 tokens, split at paragraphs when a section is longer. Tokens are counted by one `count_tokens()` function, a conservative estimate of about 4 characters per token, which step 4 replaces with the reranker's own tokenizer.
- The note title and heading path are embedded with each chunk and weighted into its full-text index; the raw chunk text is stored separately.
- Indexing is inline: chunk, embed in one batched call, then write note, version and chunks in one transaction. A provider failure returns 503 and stores nothing.
- The provider layer starts here: the `Embedder` protocol, the deterministic fake, and a Mistral embedder in `providers/mistral.py`, chosen by config. Tests use the fake. The 1024-dimension claim for `mistral-embed` is checked against the real API.
- Each chunk row carries its text, a generated `tsvector` column (`english` configuration; language-aware FTS is v2) and an embedding column. The vector index arrives with retrieval in step 4.
- The content hash covers everything a version records: title, content, tags, kind and URL. An edit or re-import that changes none of them is a no-op. A `POST` identical to a live note captured in the last few minutes returns that note instead of creating a twin, which absorbs double taps and client retries; outside that window it is a new capture.
- `PUT /notes/{id}` edits and re-indexes. It carries the version it was based on and returns 409 with the current note if that is no longer the latest, so two writers cannot silently overwrite each other. `DELETE` soft-deletes.
- Every write appends to `note_versions`. `GET /notes/{id}/versions` lists them and a restore endpoint brings one back as a new version.
- `sb import <folder>` loads a markdown folder one-way through the same path, keyed by file path, reading the frontmatter format in [demo vault](../demo-vault.md#note-format). It calls the service layer directly. Re-import is additive: a note whose file is gone is left alone, and a file whose note was deleted in the app is skipped. The summary reports both.
- Every router except health depends on one `require_owner` dependency, which lets every request through until step 7 fills it in. Rule 6 is then a change to one function, not to every route. Nothing is deployed before step 11.

Done when: the demo vault imports with one command, every chunk has both indexes populated, and an edit followed by a restore returns the original content and search results.

### 4. Retrieval

- A `QueryPlan` (search text, date range, tags, intent) is the single input to retrieval.
- One `search(plan, mode, k)` function with modes `fts`, `vector`, `hybrid` and `hybrid+rerank`.
- FTS joins the question's terms with OR. Hybrid is Reciprocal Rank Fusion over the two ranked lists.
- Date and tag filters are applied inside both queries, before ranking. Dates are whole days in the owner's time zone (config, `Europe/Paris` by default), both ends inclusive, and a note matches when it was created or updated inside the range.
- Vector search has two paths. An HNSW index serves unfiltered queries; a filtered query does an exact scan over the filtered rows, because an approximate index applies the filter after picking its nearest rows and can return nothing when few rows match. This works on any pgvector version, so it does not depend on what the step 11 host ships. A test checks that a filter matching a handful of chunks still returns all of them.
- The reranker rescores the fused top 40 and keeps 8. Every mode applies the same cap of at most 3 chunks per note to its final list, so the per-mode benchmark compares rankings rather than how much one long note crowds the list.
- The reranker is `cross-encoder/ms-marco-MiniLM-L-6-v2` as int8 ONNX (about 23 MB), run with `onnxruntime` and the Hugging Face `tokenizers` library, with no framework on top. It loads once at startup and scores in a worker thread so the event loop never blocks. Its score is the sigmoid of the logit, from 0 to 1, which gives step 5's floor a readable scale. It is chosen to run well on a laptop CPU; model name, revision and sha256 live in config, so a larger model on the Scaleway host is a config change plus a benchmark run.
- `sb fetch-reranker` downloads the pinned revision into `models/` and checks its sha256. The Dockerfile runs it at build time so the weights are baked into the image, CI caches `models/`, and it is run once locally. No weights in git, and no download at startup.
- `count_tokens()` switches to the reranker's tokenizer and counts the embedded text (titles, heading path and chunk), so a chunk plus a question of up to about 100 tokens fits the model's 512. Chunks are only rewritten when a note changes, so a local database from step 3 is reset and the demo vault imported again; nothing real is stored yet.
- `GET /search` exposes it, returning chunks with their note and scores: the FTS rank, vector distance, fused score and rerank score, each present when the mode computed it.
- `GET /notes` returns the complete list of notes matching the filters, newest first, paginated by `limit` and `offset`, with a total count.

Done when: the four modes return ranked results on the demo vault, a date filter excludes notes outside the range in every mode, and all of it is covered by tests against a real Postgres.

### 5. Sourced answers

A LangGraph graph, exposed as `POST /ask`:

1. **analyze** (only when the request asks for it): a small chat call turns the question into a query plan, resolving phrases like "last week" against today's date. Callers that pass filters themselves skip it.
2. **list intent**: answered by the filtered notes query. No generation.
3. **retrieve** and **rerank**: as in step 4.
4. **relevance floor**: if no chunk clears a minimum reranker score, answer "not found" without calling the model.
5. **generate**: a structured answer made of statements, each with citations, each citation with an exact quote. The model may instead return "not answerable".
6. **validate**: every statement cites a chunk it was given, and every quote is found in that chunk. One retry with the errors; then failing statements are dropped and the answer is marked partial, or "not found" if none survive.

`ask` is single-shot: each question stands alone.

Done when: every statement in every answer has a quote that verifies against its source, unanswerable and injection questions produce "not found" or a refusal, and "what did I capture last week" returns only last week's notes.

### 6. AI titles and background jobs

- A `jobs` table and a worker loop inside the app process: claim with `SKIP LOCKED`, retry with backoff, give up after a few attempts.
- Claiming a job moves its `run_after` forward by a lease, so a job whose process stopped mid-run is claimed again. This is what lets the app scale to zero.
- Every capture and every content edit enqueues a titling job; a pending job for the same note is reused.
- The job makes one small chat call that returns a title of at most 80 characters, cleans it, stores it as `ai_title`, and re-embeds the note's chunks with the new title.
- The human title is a separate field and is never overwritten.
- The note is delimited as untrusted in the prompt, and the model can return nothing but the title.

Done when: a note captured with no title is searchable at once and shows an AI title a few seconds later, a note with a human title keeps it, a provider failure leaves the note intact and is retried, a job abandoned mid-run is picked up again, and the injection notes produce ordinary titles.

### 7. Authentication

- Owner password login with a session cookie; the argon2 hash comes from the environment. Login is rate-limited.
- API tokens: created and revoked from the CLI and the web page, stored hashed, scoped `notes:read` / `notes:write`.
- A single dependency guards every router; health and login are the only public routes.

Done when: every endpoint from steps 3–6 rejects unauthenticated requests and accepts both a session and a token, with tests for each.

### 8. MCP server

Tools: `search`, `ask`, `list_notes`, `capture`, `get_note`, calling the service layer. The read tools take date and tag filters, and their descriptions tell the agent to fill them in, so this path never runs the analysis step.

- **8a. Token auth.** Mounted at `/mcp` over streamable HTTP, accepting an API token as bearer.
- **8b. OAuth.** Discovery endpoints, dynamic client registration, an authorize page with consent behind the owner login, PKCE token exchange with rotating refresh tokens, and revocation from the web page.

Done when (8a): Claude Code connects with a token and answers a question from the demo vault with sources.
Done when (8b): a Claude connector completes the OAuth flow and can capture a note, and revoking the grant cuts it off.

### 9. Web page

One page, as described in [product](../product.md):

- Login.
- The capture box on top: multi-line, accepts pasted text, a URL or a `.md` file, and keeps the text if saving fails.
- The timeline below, newest first: title (marked when AI-generated), first lines, date, kind.
- Ask, one tap away, with analysis on: answers shown as statements with numbered markers that open the source and highlight the quote; list questions return notes.
- A note view with edit, title editing and version history with restore.
- Settings for tokens and connected apps.

Installable to the phone's home screen. No build step.

Done when: capture, ask, edit and restore all work from a phone browser.

### 10. Evals in CI

- A golden set of about 60–80 questions, each with the notes that should be retrieved, tagged by type: identifier, paraphrase, distractor, time-based, list, and unanswerable.
- Metrics: Recall@k and MRR, reported per retrieval mode (including rerank) and per question type.
- The same table with and without AI titles. Titles for the demo vault are generated once and cached in the repo by content hash.
- Refusal: the share of unanswerable questions that get past the relevance floor, and the share of answerable ones it wrongly stops.
- Embeddings for the vault and the golden questions are cached in the repo by content hash and model name. The reranker runs locally. So CI needs no API key and the result is deterministic.
- CI fails if Recall@5 for hybrid + rerank drops below its threshold, or if too many unanswerable questions pass the floor. Thresholds are set from the first real run.
- Checks that need a live model run on demand, not on every pull request: query-plan accuracy against expected plans with a fixed "today", the share of statements whose quotes verify, and the share of unanswerable questions answered anyway.

Done when: a pull request that degrades retrieval or refusal fails CI, and the README shows the table of results per mode.

### 11. Personal instance on Scaleway

- Deploy the image as a Serverless Container on a Serverless SQL Database and measure the wake-up time: capture from the phone, the web page, and a first MCP call from Claude after a quiet spell.
- Choose between that and an always-on Instance (compose with Caddy), using the measurements, and record the choice and the numbers in the architecture doc. The trade-off is in its [Hosting options](../architecture.md#hosting-options).
- Backups for the chosen option, and a restore drill on a scratch database before any real note goes in.

Done when: the instance is reachable over HTTPS, the hosting choice is recorded with its measurements, a restore has been tested, and a note captured from the phone is searchable from Claude.

## Order and dependencies

Steps 1–4 and 7–9 need no provider and can be completed against fakes (the reranker is local and real from the start). Steps 5 and 6 need a chat model and step 10 needs real embeddings and titles for meaningful numbers, so all three are built against fakes first and finalised once the Mistral key exists. Step 11 comes last and is the first point where real notes are involved.

Step 8b is the piece most likely to overrun. 8a makes the MCP server usable without it, so 8b can slip behind steps 9–11 if needed.
