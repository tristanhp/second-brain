# Architecture

How Second Brain is put together and why. [Product](product.md) says what it is for its user, and the [MVP plan](plans/mvp.md) says what gets built in which order; this document says what shape it has.

> Status: being built step by step; see the [MVP plan](plans/mvp.md). Items marked **verify** rest on documentation that was not checked first-hand and must be confirmed when implemented.

## Goals and constraints

- **Two jobs, one codebase.** It is a portfolio piece that interviewers read, and a tool its owner uses every day on real notes. Every choice has to hold for both.
- **Single user.** One owner. No sign-up, no user table, no multi-tenancy.
- **Sovereignty.** French model provider (Mistral), French host (Scaleway). Real notes never enter this repository.
- **Notes are data, never instructions.** Enforced in prompts, in the answering graph and in the eval suite.
- **Small enough to explain.** One process, one database. The same image runs on one VM or scaled to zero.

## Decisions

| Topic | Decision | Main reason |
|---|---|---|
| Source of truth | Postgres. Markdown folders are a one-way import. | Fits API and MCP capture; no file sync to get wrong. |
| Note lifecycle | Editable, with full version history | Real use needs edits; history lets agent changes be undone in v2. |
| Indexing | Inline in the capture request | A note is searchable when the call returns. |
| AI titles | Generated for every note by a background job; the human title is kept separately | Quick captures have no useful title, and titles drive retrieval. Capture never waits for it. |
| Background work | A Postgres-backed job table, worked by a loop inside the app process whenever it is up | Needed for AI titles; no extra service to run, and nothing is lost if the process stops. |
| Database access | SQLAlchemy 2 + Alembic; hand-written SQL for retrieval | Standard stack, while the FTS, vector and RRF queries stay readable. |
| Models | Mistral API for chat and embeddings (`mistral-embed`, 1024 dimensions) | One model vendor; prepaid credits cap spend. |
| Chunk text | Note title and heading path are embedded and indexed with each chunk | A section like "Decision" means nothing without its note's topic. |
| Reranking | A small local cross-encoder after fusion, no LLM call | Better top results, and a relevance score to refuse on, at no per-question cost. |
| Query understanding | Callers may pass filters; an LLM analysis step runs only when asked to | Agents already understand the question; the web page needs help with "last week". |
| Answers | Statements, each with citations and a quote verified against the source | Every claim can be checked; unsupported claims are dropped. |
| Refusal | Relevance floor, then model abstention, then validation | The system says "not found" rather than guess. |
| Conversation | `ask` is single-shot | Agents hold their own conversation; real multi-turn is v2. |
| Hosting | Scaleway, either an always-on Instance or scale-to-zero serverless, chosen at step 11. The app is built to run unchanged on both. | Serverless could cut a fixed bill of about €10–12 a month to a few euros, at the cost of a wait on wake-up that has to be measured before choosing. |
| Auth | Owner password login (session cookie) plus revocable API tokens | Real notes on the public internet need real auth, without a user system. |
| MCP | Streamable HTTP mounted in the app, with OAuth | Reachable from Claude on any device, including the phone. |
| Public demo | Separate deployment on the demo vault: search and ask only, rate-limited | Shows the product without exposing a write surface or the bill. |

## System overview

```mermaid
flowchart LR
    browser[Web page] -->|session cookie| caddy
    claude[Claude and other agents] -->|OAuth or API token| caddy
    caddy[HTTPS: Caddy or Scaleway's endpoint] --> app

    subgraph app[FastAPI app, one process]
        api[REST routers]
        mcp[MCP server at /mcp]
        auth[Auth: login, tokens, OAuth]
        services[Service layer]
        api --> services
        mcp --> services
    end

    services --> pg[(Postgres: notes, versions, chunks, FTS, pgvector)]
    services --> providers[Provider interface]
    providers --> mistral[Mistral API]
```

The REST API and the MCP server are two thin adapters over the same service layer. Neither contains logic of its own, so a behaviour tested through one holds for the other.

## Code layout

```
src/second_brain/
  config.py        settings from environment (pydantic-settings)
  db/              engine, ORM models, session handling
  schemas/         Pydantic request, response and answer models (answer.py: model drafts, /ask result)
  services/
    notes.py       capture, edit, delete, restore, version history
    titling.py     AI title generation and re-indexing
    jobs.py        job table, worker loop, retries
    chunking.py    markdown-heading chunker with a size cap
    retrieval.py   fts, vector and hybrid search with filters (raw SQL)
    filters.py     date and tag filters, shared with the notes list
    rerank.py      local cross-encoder
    query_plan.py  the QueryPlan model and the LLM analysis step
    answering.py   the LangGraph graph and answer validation
    importer.py    one-way markdown folder import
  providers/
    base.py        ChatModel and Embedder protocols
    mistral.py     the only module that imports the Mistral SDK
    fake.py        deterministic fakes for tests and CI
  auth/            password check, sessions, API tokens, OAuth server
  api/             FastAPI routers and dependencies
  mcp/             MCP tool definitions
  web/             serves the web page, built into web/static
  evals/           golden set runner and metrics
  cli.py           import, run-jobs, re-embed, token, set-password, logout-everywhere
frontend/          the web page: React and TypeScript, built by Vite
migrations/        Alembic
demo_vault/        invented notes (see demo-vault.md)
evals/             golden questions, cached embeddings and titles, and results; the runner lives in src/second_brain/evals
```

Dependency rule: `api` and `mcp` depend on `services`; `services` depend on `db` and `providers.base`; nothing outside `providers/mistral.py` imports a provider SDK.

## Data model

```
notes            id, title, ai_title, content, tags[], content_hash, kind, source,
                 source_path, source_url, version, created_at, updated_at, deleted_at
jobs             id, kind, note_id, status, attempts, run_after, last_error,
                 created_at
note_versions    id, note_id, version, title, content, tags[], content_hash,
                 author, created_at
chunks           id, note_id, ordinal, title, heading_path, text,
                 tsv (generated tsvector), embedding vector(1024), embedding_model
api_tokens       id, name, prefix, token_hash, scopes[], created_at, expires_at,
                 last_used_at, revoked_at
auth_state       id (always 1), session_epoch
login_attempts   id, ip, attempted_at
oauth_clients    client_id, info (the registration, as JSON), created_at
oauth_grants     id, client_id, scopes[], resource, created_at, last_used_at, revoked_at
oauth_codes      code_hash, grant_id, code_challenge, redirect_uri, expires_at
oauth_tokens     token_hash, grant_id, kind (access | refresh), expires_at, spent_at
usage_counters   day, kind, count, tokens          (demo rate and spend limits)
app_meta         key, value                        (embedding model and dimension)
```

- `notes` holds the current state. Every write appends the new state to `note_versions`, with `author` recording who made it (`owner`, `import`, or an MCP client name).
- `title` is the human title and may be empty. `ai_title` is generated. It is derived data, like an embedding: changing it does not create a version or move `updated_at`. Only the titling job writes it; an owner who edits an AI title is setting the human title.
- `kind` is `thought`, `note` or `link`. A link note stores its URL in `source_url` and the owner's comment as content; the page is not fetched in the MVP.
- Only the current version is chunked and indexed. History is readable and restorable, not searchable.
- Restoring a version is a new write, so history is append-only.
- Delete is a soft delete (`deleted_at`) that removes the chunks. A CLI command purges for real.
- `tsv` is a generated column, so the full-text index can never drift from the text. It is weighted: title highest, heading path next, body last. The note title is copied onto each chunk row for this; chunks are rewritten on every note write, so the copy cannot go stale.
- `app_meta` records the embedding model and dimension the vault was indexed with. On startup the app compares them with config and refuses to serve vector search on a mismatch until `sb reembed` has run.

## Capture and indexing

1. Validate the request; compute the content hash. An unchanged note is a no-op.
2. Chunk the markdown by heading, with a size cap.
3. Embed all chunks in one batched call. This happens before the database transaction opens, so no transaction is held across a network call.
4. In one transaction: write the note, append the version, replace the chunks.

If the embedding call fails, the request fails with a 503 and nothing is stored. This is the accepted cost of inline indexing: capture depends on the provider being up. The web page keeps the text in the box so nothing is lost.

Editing a note runs the same path. Import is the same path too, keyed by `source_path` so re-importing a changed file creates a new version rather than a duplicate note.

Imported files carry their metadata in optional YAML frontmatter (`created`, `updated`, `tags`, `kind`, `url`), and a leading `# heading` is the human title. Missing fields fall back to the file's dates and to inference, so an Obsidian vault imports as it is. The format is specified in [demo vault](demo-vault.md#note-format).

From step 6, the same transaction enqueues a titling job.

Duplicates: the content hash covers title, content, tags, kind and URL, so an edit or re-import that changes none of them is a no-op. A capture identical to a live note from the last few minutes returns that note, because a phone retry on a flaky network should not create a twin, while the same thought captured weeks apart is two captures with two dates.

Concurrent edits: an edit carries the version it was based on, and is refused with a 409 if the note has moved on. Every write is a version anyway, but an agent overwriting the owner should be visible at once, not found later in the history.

Re-import is additive. The app is the source of truth, so a note whose file has disappeared stays, and a note deleted in the app is not brought back by its file.

## AI titles and background jobs

Capture indexes the note at once, using the human title if there is one and the first line otherwise. A background job then gives it an AI title:

1. One small chat call reads the note's content and URL and returns structured output with a single field: a title of at most 80 characters.
2. The title is cleaned: no markdown, no URLs, one line.
3. The note is chunked and embedded again, since the titles are part of the embedded text and count towards the chunk size. Then one transaction writes `notes.ai_title` and replaces the chunks, provided the note is still at the version the job read; otherwise the job starts over.

The text indexed with each chunk is the human title, the AI title and the heading path together. On an untitled note the AI title takes the place of the first line.

Every note is embedded twice as a result, once at capture and once after titling. At this scale that is a fraction of a cent per note, and it keeps the note searchable immediately.

Jobs live in a `jobs` table. A loop inside the app process claims them with `SELECT ... FOR UPDATE SKIP LOCKED`, retries failures with a backoff, and after five attempts marks the job failed, leaving the note as captured. `sb run-jobs --retry-failed` queues failed jobs again. An edit that changes the content or URL enqueues a new titling job, and the old AI title stays until it is replaced; a note never has two unfinished jobs.

The loop does not poll, because regular queries would keep a serverless database awake. A capture or edit signals it in memory; it drains the queue, then sleeps until the earliest `run_after`, or until the next signal if nothing is queued. Jobs queued by another process wait for that signal or a restart, so `sb import` drains the queue itself before it exits.

The table is the queue and the loop is only its consumer, so a job outlives the process that should have run it. Claiming a job moves its `run_after` forward by a lease; a job whose process stopped mid-run is claimed again once the lease runs out. The loop starts with the app and runs while it is up, which is all the scale-to-zero option needs (see [Hosting options](#hosting-options)).

This is the one place where a model reads a note outside of answering a question, so the same rule applies: the note is delimited as untrusted, the model has no tools, and the only thing it can produce is a short title. The injection notes in the demo vault are checked here as well.

In the benchmark, AI titles are cached in the repo by a hash of the content and URL they are made from, so CI stays deterministic, and retrieval is reported with and without them.

## RAG pipeline

The pipeline has to serve four kinds of question: fact lookup, synthesis across notes, time-based ("what did I capture last week?") and lists ("all notes tagged interview"). Similarity search alone handles only the first two, which is why there is a query plan in front of it.

```mermaid
flowchart TD
    q[Question, optional filters] --> a{Analysis requested?}
    a -->|yes| analyze[analyze: LLM builds the query plan]
    a -->|no| plan[Plan built from the caller's parameters]
    analyze --> intent{Intent}
    plan --> intent
    intent -->|list| list[Filtered SQL query, complete result, no generation]
    intent -->|answer| retrieve[retrieve: FTS + vector, filtered, fused with RRF]
    retrieve --> rerank[rerank: local cross-encoder]
    rerank --> floor{Best score above the floor?}
    floor -->|no| nf[Not found]
    floor -->|yes| generate[generate: statements with citations and quotes]
    generate --> validate{validate}
    validate -->|ok| ans[Answer]
    validate -->|fail, first time| generate
    validate -->|nothing valid left| nf
```

### Chunking

- Split on markdown headings. A section longer than the size cap is split again at paragraph boundaries. No overlap.
- The cap is about 400 tokens, counted with the reranker's tokenizer over the titles, heading path and chunk. The exact value is tuned on the benchmark, but it is bounded by the reranker, whose small models read at most 512 tokens of question plus chunk.
- A short note is a single chunk, so short notes are always retrieved whole.
- The text that is embedded is `titles > heading path`, a blank line, then the chunk, where titles are the human and AI titles. The stored `text` is the raw chunk, used for display and for quote checking.

### Query plan

Everything downstream works from one structure:

```
QueryPlan  search_text, date_from, date_to, tags[], intent (answer | list)
```

There are two ways to get one:

- **From the caller.** `ask` and `search` accept `from`, `to` and `tags`. An agent calling over MCP understands the question already and fills these in itself. No extra model call.
- **From the analysis step.** When the request sets `analyze: true`, which the web page does, a small chat call turns the typed question into a plan using structured output. It is given today's date, the owner's time zone and the dates of this week and last week, computed in code because a small model gets them wrong. An answer is then searched with the question as typed, which retrieves slightly better than the model's keywords; the keywords are only the text condition of a list. It fills no tags, and a "list" with no words, dates or tags is treated as a question. Filters the caller also passes win over the model's, field by field.

The analysis step reads only the question, never note text, so a note cannot influence it.

A date range matches a note that was created or updated inside it.

### List intent

A list question is a database query, not a generation task. The plan's filters, plus its search text as a full-text condition when present, run as SQL and return the complete, paginated set of matching notes with a total count. No chat call is made. The same query backs `GET /notes` and the MCP `list_notes` tool.

### Retrieval

One function, `search(plan, mode, k)`, with switchable modes:

- **fts**: the question's terms joined with OR against the weighted `tsv`, ranked with `ts_rank_cd`. OR matters: a natural-language question under AND semantics matches nothing.
- **vector**: cosine distance (`<=>`) against `embedding`.
- **hybrid**: Reciprocal Rank Fusion over the top 50 of each list, `score = Σ 1 / (60 + rank)`.
- **hybrid + rerank**: the fused top 40 rescored by the cross-encoder.

All of it is plain SQL in `retrieval.py`. Filters from the plan are applied inside both queries, before ranking; `filters.py` defines them once for retrieval and the notes list. Vector search uses the HNSW index when unfiltered and an exact scan over the filtered rows otherwise, since approximate indexes can under-return behind a filter and the filtered set is small. The unfiltered query raises `hnsw.ef_search` to 100, because the default of 40 would cap the 50 candidates. Every mode returns at most 3 chunks from any one note.

The embedder exposes `embed_documents` and `embed_query` separately. Mistral treats both the same, but some models expect an instruction in front of queries, and the v2 provider comparison needs that seam.

### Reranking

The official `onnxruntime` builds send telemetry to Microsoft by default. The app holds private notes, so the package sets `ORT_DISABLE_TELEMETRY=1` before the library is ever imported.

A small cross-encoder runs in the app process on CPU through ONNX. It scores each of the 40 fused candidates against the question and keeps the best 8, with the same cap of 3 chunks per note as every mode, so a long note cannot crowd out the others. Candidates are scored four at a time, shortest first, to limit padding. On a laptop CPU this takes about 0.4 s for 40 demo-vault chunks and up to about 1.7 s if all 40 are near the size cap. The int8 model's scores vary very slightly with the other passages in a batch, so the same candidates always give the same scores, but a different candidate set can shift one by a few hundredths.

It makes no API call, so it costs nothing per question, sends note text nowhere, and is deterministic, which lets CI run and gate on it. The model weights are baked into the Docker image. The first model is English-only; the multilingual swap comes with the bilingual vault in v2.

### Answering

A LangGraph graph: **analyze** (optional) **→ retrieve → rerank → generate → validate**, with "not found" as an explicit outcome.

`generate` returns structured output:

```
Answer     outcome (answered | not_answerable), statements[]
Statement  text, citations[]
Citation   source (S1..S8), quote
```

Retrieved chunks are placed in the prompt inside delimiters and labelled as untrusted content, each under a short label (`S1` to `S8`) with its note title, dates, tags and heading path. Citations name the label and are mapped back to chunk ids after generation, so the model never handles database ids. The graph has no tools, so even a successful injection can only produce a wrong answer, and the guards below and the injection evals exist to catch that.

The graph has no checkpointer: `ask` is single-shot and nothing about a question outlives the request. The service yields progress events (analyzing, searching, writing, checking) and then the result, which has an outcome of `answered`, `partial`, `not_found` or `list` and carries the query plan it used. `POST /ask` streams those events as server-sent events when the request sends `Accept: text/event-stream` and otherwise returns the result as one JSON response; the MCP tool uses the JSON form. Statements are never streamed before validation, since one may still be dropped.

### Guards against invented answers

No pipeline can promise zero hallucination. This one stacks four checks and measures what gets through.

1. **Relevance floor.** If no chunk clears a minimum reranker score, the answer is "not found" and the chat model is never called. The floor is conservative: just under the lowest top score of any answerable golden question, with a margin. It stops clear misses only and leaves near misses to abstention and validation, so it never turns an answerable question into "not found". On the demo vault with `mistral-embed`, that floor is 5e-6: the English cross-encoder scores paraphrased questions as low as 1e-5, in the same range as unanswerable ones, so it separates little. Abstention is the guard that does the work.
2. **Abstention.** The model can return `not_answerable` instead of statements.
3. **Citations.** Every statement must cite at least one chunk, and it must be one of the chunks the model was given.
4. **Verified quotes.** Every citation carries an exact quote, checked by string match against the chunk's stored text after normalising whitespace, case and typographic quotes. Quotes shorter than 8 characters after normalising are rejected.

On a validation failure the model gets one retry with the errors. After that, statements that still fail are dropped and the answer is marked partial; if none survive, the answer is "not found".

None of this stops a model from repeating a note's planted instruction as a fact, with a quote that verifies. The prompt tells it to ignore text addressed to a model, which lowers the rate, and the injection eval measures what remains.

A verified quote proves the source says those words. It does not prove the statement follows from them; that is the job of the faithfulness judge in v2.

### Model calls per question

| Path | Chat calls |
|---|---|
| Agent over MCP, answer | 1 (2 on a retry) |
| Web page, answer | 2 (3 on a retry) |
| List question | 0 from an agent, 1 from the web page |
| Stopped by the relevance floor | 0 from an agent, 1 from the web page |

Plus one embedding call for the question whenever vector search runs. Capture costs one chat call (the title) and two embedding calls per note.

### Known limits

- Synthesis is bounded by the 8 chunks the model reads. A very broad question gets an answer from the best 8, not from everything.
- Questions that need two lookups in sequence ("who did I meet at the event I went to after the Paris trip?") are not handled.
- Counts and exhaustive lists are only reliable through list intent.
- Answers are not repeatable: the chat model varies between identical calls, even with a fixed seed. Retrieval, reranking and quote checking do repeat.
- A verified quote does not prove the statement follows from it, and a note's planted instruction can make the model decline or repeat it. The measurements and ideas to try are in the [MVP plan](plans/mvp.md#5-sourced-answers).

## Providers

| Role | Model | Notes |
|---|---|---|
| Chat | A dated `mistral-small` version, pinned in config | Needs structured output. Pinned so answers and eval numbers only change with a commit. |
| Embeddings | `mistral-embed`, 1024 dimensions | **Verify** dimension and context length before the first migration. |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2`, int8 ONNX, pinned by revision and sha256 in config | Local, not a Mistral model. Chosen to run on a laptop CPU. **Verify** its latency on the target host at step 11, and benchmark a larger model there if it allows. |
| Speech (v2) | Voxtral | Same provider module. |

Billing is prepaid pay-as-you-go, with no monthly plan. Requests fail with HTTP 402 when the balance reaches zero, which makes the credit balance a hard ceiling on spend. **Verify** Mistral's data-retention terms for API traffic before importing real notes.

Scaleway Generative APIs is the planned second provider in v2 (`qwen3-embedding-8b`, which also works at 1024 dimensions, so comparing it needs a re-embed and no schema change). Background and the full comparison are in the embedding options write-up shared during design.

## Authentication

Three ways in, one owner behind all of them.

| Caller | Mechanism |
|---|---|
| Web page | Password login, then a signed, `HttpOnly`, `Secure`, `SameSite=Lax` session cookie. The password hash (argon2) lives in the environment. |
| Scripts, Claude Code | `Authorization: Bearer` API token. Stored hashed, named, scoped, revocable, with last-used time. |
| Claude connectors and other remote agents | OAuth 2.1 authorization code with PKCE. |

Every route requires authentication except health, login, the web page's own files (`/` and `/static`, which hold no notes) and the OAuth protocol endpoints (metadata, `/register`, `/authorize`, `/token`, `/revoke`, `/oauth/consent`), each of which authenticates its caller itself. `tests/test_auth.py` calls every operation in the API schema without credentials, so a route added without a guard fails there.

Scopes are `notes:read` and `notes:write`, shared by API tokens and OAuth grants. Each route names the one it needs, and neither implies the other: capture, edit, delete and restore need write; everything else, including `POST /ask`, needs read. A web session has both.

**Sessions.** The cookie is signed with `SESSION_SECRET`, lasts 30 days and is reissued once it is a day old. It carries a session epoch that is also stored in `auth_state`. Logging out clears the cookie; "log out everywhere" (`POST /auth/logout-everywhere`, `sb logout-everywhere`) bumps the epoch, which invalidates every cookie issued before. The cost is one small read per cookie request, and nothing about sessions lives in the process.

**Login.** `sb set-password` prints the argon2 hash for `OWNER_PASSWORD_HASH`. With no hash or no secret set, login answers 503 rather than letting anyone in. Failed attempts go into `login_attempts` and count over a sliding 15 minutes: 5 per IP and 20 overall, then 429 with `Retry-After`. Behind a proxy, the IP is the proxy's unless uvicorn's `--forwarded-allow-ips` names it, which step 11 must set for the chosen hosting.

**CSRF.** A cookie-authenticated `POST`, `PUT` or `DELETE` is rejected unless its `Origin` header names the app's own host. Bearer requests skip the check, since a browser never attaches those by itself.

**API tokens.** `sb_` plus 32 random bytes, shown once, stored as a SHA-256 hash (the token is random, so a slow hash adds nothing) with its first characters kept for display. The default scope is read; write must be asked for. A token has no expiry unless one is set. `last_used_at` is written at most once a minute. Tokens are made and revoked with `sb token create|list|revoke`, or over HTTP with a login session only: a leaked token cannot create others or extend itself. A write made with a token is recorded in the version history as `token:<name>`, and one made from the web page as `owner`.

### OAuth for MCP

The app is both the resource server and its own authorization server. The MCP SDK's handlers (`create_auth_routes`) do the protocol; `auth/oauth.py` is the Postgres storage and policy behind them, and `api/oauth.py` is the browser side.

- Discovery: `/.well-known/oauth-authorization-server` and `/.well-known/oauth-protected-resource/mcp`. A 401 from `/mcp` carries `WWW-Authenticate: Bearer resource_metadata="..."` pointing at the second, which is how a client finds the rest. The URLs are built from `PUBLIC_URL`, which must be the public https address when deployed.
- `POST /register`: dynamic client registration, open because Claude connectors register themselves. Redirect URIs must be https or loopback http. A client can do nothing until the owner consents, so unapproved clients are bounded (50 at a time) and deleted after a day, which is the registration limit; no table counts requests.
- `GET /authorize`: the SDK validates the client, redirect URI and PKCE challenge, then sends the browser to `/oauth/consent` with the request in a signed, 15-minute URL parameter. Nothing about a pending request is stored.
- `/oauth/consent`: asks for the owner's password if there is no session (the same check and failure limit as `/auth/login`), then names the client and its redirect host and lists the scopes as checkboxes. The owner may leave one unticked. Approving is a cookie-authenticated `POST`, so it gets the `Origin` check, and the page cannot be framed. These are two small server-rendered forms that work without script, with their own stylesheet in the web page's colours.
- `POST /token`: PKCE (S256) code exchange and refresh. A code is single use and lasts 5 minutes. Access tokens (`sbo_...`) last an hour. Refresh tokens (`sbr_...`) last 90 days from their last use: each exchange spends the token and issues a fresh pair. Presenting a spent refresh token revokes the whole grant, since a copy exists somewhere. Everything is stored as a SHA-256 hash.
- Revocation: `POST /revoke` (RFC 7009) for the client, `GET /oauth/grants` and `DELETE /oauth/grants/{id}` for the owner (a session only, like token management), and `sb oauth list|revoke`. Revoking either token of a grant, or the grant, ends it: every token it issued stops working at once, because each request checks the grant.

A grant fixes its scopes; a refresh request asking for fewer still gets the grant's. An OAuth access token is accepted on `/mcp` only. The REST routes refuse it, so approving a connector never grants more than the MCP tools. A write made with one is recorded as `oauth:<client name>`; the name is the client's own claim and is only a label.

## Web page

A React app in `frontend/`, built by Vite into static files that FastAPI serves. It calls the same API as any other client. It is public because it contains no notes; everything private is fetched with the session cookie.

- **Components** come from [Ephemera](https://github.com/kerrshift/ephemera) (MIT), a paper-styled shadcn/ui registry on Radix and Tailwind. The ones used are copied into `frontend/src/components/paper` from commit `838395f`, licence included, so the page does not depend on a young project staying around. A library was chosen over hand-written controls because the first, hand-written version looked generic.
- **The build** runs in the Docker image and in CI. The output is not committed; without it `/` answers 503 and the API works as usual. `npm run dev` serves the page with reload and passes API calls to a local app.
- **Views** live in the URL's fragment (`/#/note/<id>`, `/#/settings`), so the back button works and nothing collides with API paths. On a wide screen the note opens beside the timeline or answer; on a phone it replaces it.
- **Note text is untrusted**, here too. It is turned into elements and text nodes by a small renderer of our own (`lib/markdown.ts`), never parsed as HTML: headings, lists, quotes, code, emphasis and http links; tables and images stay as typed. The Content-Security-Policy allows no inline script, nothing from another origin and (with Trusted Types) no `innerHTML`. The one inline style is the element Radix adds to lock scrolling behind a dialog, allowed by a nonce that is new on each load.
- **Quote highlighting.** Quotes are verified against the markdown source but shown rendered, so the page matches them on letters and digits only.
- **Drafts.** The capture box is kept in `localStorage` until the server has the note.
- **Search and ask share one box.** Typing runs `GET /search` after a short pause (one embedding call); Ask runs `POST /ask` with analysis, streamed.
- **Installable** through a web manifest. There is no service worker, so the page needs the network.
- Fonts (Fraunces, Courier Prime and Caveat, all OFL) are bundled and served by the app, so no visit is reported to a font host.

Scripts are checked in a browser by hand; the tests cover what is served, the headers and that no source parses text as markup.

## MCP server

Mounted at `/mcp` over streamable HTTP, stateless. Tools: `search`, `ask`, `list_notes`, `capture`, `get_note`. `capture` needs `notes:write`; the others need `notes:read`. All five are always listed; calling one the credential lacks the scope for returns a tool error that names the scope.

`/mcp` accepts a bearer token and nothing else, never a cookie. It uses the same `bearer_principal` function as the REST routes, so one function decides what a credential is worth, and a write records `token:<name>` as its author. The SDK's session manager runs in a task of its own, started and stopped by the app's lifespan.

`search`, `ask` and `list_notes` take `date_from`, `date_to` and `tags`, and their descriptions tell the agent to fill them in from the user's question. The MCP path never runs the analysis step.

Tool results contain note text. Each tool declares an output schema and returns structured content that keeps note text (`content`, `text`, `quote`) apart from metadata. The text block that accompanies it, for clients that read only text, fences each note body between markers carrying a random key, so a note cannot close its own fence.

## Deployment

### Hosting options

Two shapes are possible on Scaleway, and the app is built so that either works without a code change. The choice is made at step 11, once the wake-up time has been measured on the real thing.

| | Always-on | Scale to zero |
|---|---|---|
| App | An Instance (DEV1-S, 2 GB) running docker compose | A Serverless Container with a minimum scale of 0 |
| Database | Postgres with pgvector, in the same compose file | Serverless SQL Database (Postgres, pgvector supported) with a minimum of 0 vCPU |
| HTTPS | Caddy | Scaleway's endpoint, with the custom domain |
| Backups | Nightly `pg_dump` to Object Storage, plus volume snapshots | Built-in backups kept 7 days, plus a weekly `pg_dump` to Object Storage from a scheduled job, so one copy lives outside the database service |
| Cost | About €10–12 a month, fixed: the Instance and its public IPv4 address | About €1–5 a month, depending on use: the container likely stays in the free allowance, and the database bills storage plus at least 5 minutes of compute per wake |
| First request after idle | Instant | Waits for the container to start, then for the database to wake. **Verify** how long. |

Costs are Scaleway list prices in November 2026 and exclude Mistral.

Mixing the two is ruled out. An always-on app keeps a serverless database awake through its connection pool, which costs more than either option, about €100 a month per vCPU.

### What keeps the app serverless-ready

These hold whichever option is chosen, so each is built in the step that needs it, not at step 11.

- **No state in the process.** Sessions are signed cookies; OAuth grants and `usage_counters` live in Postgres; MCP is stateless. Any fresh container can serve any request.
- **Jobs survive the process.** The job table is the queue and a lease brings back jobs whose process stopped (see [AI titles and background jobs](#ai-titles-and-background-jobs)). A container normally stays up a little after a capture returns, so a title still lands within seconds; otherwise it lands on the next wake. There are no scheduled wake-ups to drain the queue: each would wake the database and be billed its 5-minute minimum, about €30 a month at one every 15 minutes.
- **Migrations are a deploy step.** `alembic upgrade head` runs before a new version takes traffic, never inside the app's startup, so containers starting together cannot race on it.
- **Connections close when idle.** The pool must not hold connections open indefinitely, or a serverless database never sleeps. Session settings such as `hnsw.ef_search` use `SET LOCAL` inside the transaction, which Serverless SQL Database requires. **Verify** what exactly keeps it awake.
- **Quick to start.** The image stays lean and the reranker loads once at startup. The web page calls `/health` as soon as it opens, so the app wakes while the owner types.

### Deployments

Two deployments of the same image:

| | Personal | Public demo |
|---|---|---|
| Data | Real notes | Demo vault only |
| `APP_MODE` | `personal` | `demo` |
| Access | Owner only | Anonymous search and ask |
| Writes | Yes | Disabled: no capture, edit, tokens or OAuth |
| Background jobs | Yes | Off; the demo vault is loaded with its titles already generated |

Backups for the personal deployment follow the hosting option above. A restore is tested before real notes are trusted to it.

Demo limits, enforced in the app through `usage_counters`: a per-IP rate limit and a global daily budget of model calls, after which `ask` returns a clear "demo budget reached" message. The Mistral prepaid balance is the final backstop, and the demo uses its own API key.

The personal deployment is set up by hand at the end of the MVP. Terraform and the public demo follow in v2.

## Testing and evals

- Tests run against a real Postgres. Only the chat and embedding calls are faked.
- The fake embedder is deterministic (derived from a hash of the text), so retrieval tests are stable.
- Retrieval evals in CI use real embeddings cached in the repo, keyed by content hash and model name. CI needs no API key and the numbers are reproducible. At 1024 dimensions the cache for the demo vault is just under 2 MB. A missing entry fails the run instead of calling the network.
- The reranker is local and deterministic, so it runs in CI as a fourth retrieval mode.
- The golden set (`evals/golden.yaml`) covers six retrieval question types: identifier, paraphrase, distractor, time-based, list and unanswerable. A seventh, injection, checks that answers ignore instructions planted in notes. "Today" is fixed at 2026-11-20 so time-based questions are reproducible.
- CI recomputes retrieval and fails if Recall@5 for hybrid + rerank falls more than one question below the committed baseline. It does not gate on unanswerable questions passing the relevance floor, because they all do.
- Evals that need a live model run locally, and their results are committed with a fingerprint of the prompts, models, code and data behind them. CI fails if the fingerprint is stale, if too many unanswerable questions were answered, or if too many answerable ones were declined. Query-plan accuracy (against expected plans, with a fixed "today"), first-draft quote verification and injection leaks are reported without a gate.

## Risks and open points

- **OAuth scope.** It was the piece most likely to overrun, so API-token auth on `/mcp` was built first and OAuth added on top of it. The one thing left to verify is a real Claude connector completing the flow against a deployed instance (step 11), since the tests drive the protocol with a stand-in client.
- **Capture depends on Mistral being up**, because the first embedding is inline. Accepted for the MVP. The job table now exists, so moving that embedding into a job is a small change if it hurts in daily use.
- **AI titles can be wrong or bland.** A poor title is embedded with every chunk of its note. The with-and-without benchmark shows whether titles help on balance, and the owner can put their own title over it.
- **Quote checking will cost some answers.** A model that paraphrases instead of quoting fails validation, so some answerable questions will come back partial or "not found". The on-demand evals measure this; if the rate is too high, the fallback is per-statement citations without quotes.
- **Reranker on small hardware.** It adds memory and CPU time to every question. Latency is measured on the real host before the size is fixed.
- **Wake-up time, if the app scales to zero.** The first request after a quiet spell waits for the container and then the database. Quick capture from the phone feels it most, and an MCP client may time out on the first call. If it is too slow, the always-on option is the fallback, with no code change.
- **Unverified facts**, each marked above: `mistral-embed` dimension, Mistral retention terms, MCP authorization details, the reranker model, filtered vector search behaviour, serverless wake-up time and what keeps Serverless SQL Database awake.
- **One host, no redundancy.** Acceptable for one user; the backup and restore drill is what makes it safe.
