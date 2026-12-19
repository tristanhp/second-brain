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
| Web UI | A React app served by FastAPI, phone first, installable |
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

1. **analyze** (only when the request asks for it): a small chat call turns the question into a query plan, resolving phrases like "last week" against today's date. Filters the caller passes win over the ones the model proposes, field by field.
2. **list intent**: answered by the filtered notes query, the same one as `GET /notes`. No generation.
3. **retrieve** and **rerank**: as in step 4.
4. **relevance floor**: if no chunk clears a minimum reranker score, answer "not found" without calling the model.
5. **generate**: a structured answer made of statements, each with citations, each citation with an exact quote. The model may instead return "not answerable".
6. **validate**: every statement cites a chunk it was given, and every quote is found in that chunk. One retry with the errors; then failing statements are dropped and the answer is marked partial, or "not found" if none survive.

`ask` is single-shot: each question stands alone. The graph has no checkpointer, so nothing about a question outlives the request.

Settled for this step:

- **Chat model.** The `ChatModel` protocol joins `Embedder` in `providers/base.py`, with structured output as its only mode. The Mistral default is a dated `mistral-small` version pinned in config and confirmed against the API when built, so answers and eval numbers only change with a commit. A provider failure is a 503, as for capture.
- **Fake chat model.** Tests script exact replies to drive validate and retry (a quote not in the chunk, a chunk it was not given, an abstention). Without a script, the fake quotes the first sentence of the top chunk, so `CHAT=fake` gives a working `/ask` locally and in the end-to-end tests.
- **Chunk labels.** The prompt labels the reranked chunks `S1` to `S8`, each with its note title, dates, tags and heading path inside the untrusted-content delimiters. Citations use those labels and are mapped back to chunk ids, so the model never handles database ids.
- **Relevance floor.** Conservative: just under the lowest top reranker score of any answerable golden question, with a margin, and set in config. It only stops clear misses; near misses such as "what is my passport number?" reach the model, which should abstain, with validation behind it. Measured with real `mistral-embed` vectors on the demo vault, the lowest top score of any answerable golden question is 1.1e-5, and three unanswerable ones score above it (2e-5, 3e-5, 1e-4; four more score 0.5 to 0.8). So the floor is set to 5e-6 and does almost nothing on this English cross-encoder: it is a guard against an empty or hopeless retrieval, and abstention plus validation carry the unanswerable questions. A better-calibrated or multilingual reranker is where a useful floor would come from.
- **Analysis.** It reads dates and intent only. An answer is searched with the question as typed, which on the golden set retrieved at least as many expected notes as the model's keywords; the keywords are only the text condition of a list, and a list with no words, dates or tags is treated as a question. The prompt states this week's and last week's dates, computed in code, because the model got "last week" wrong. Tags come only from the caller: a model does not know which tags exist, and an invented one would match nothing.
- **Quotes.** At least 8 characters after normalisation, so a single short word cannot verify a statement while a code with its surrounding words can.
- **Delivery.** The service yields progress events (analyzing, searching, writing, checking) and then the result. `POST /ask` streams them as server-sent events when the request sends `Accept: text/event-stream`, and otherwise returns the result as one JSON response. Statements are never streamed before validation, since one may be dropped. The MCP tool and tests use the JSON form.
- **Result.** An outcome of `answered`, `partial`, `not_found` or `list`; statements with citations (chunk, note, quote) for answers; the notes and total count for lists; and the query plan that was used, so the caller can see how "last week" was read.
- **Live check.** A pytest marked `live`, opt-in (`pytest -m live`) and so skipped in CI, runs golden questions through `/ask` on real Mistral: identifier questions must be answered from the right note, unanswerable ones must be "not found", and "last week" must list exactly last week's notes. Injection questions run three times each and report how often the planted payload reaches the answer, rather than gating on it. Step 10 turns it into the CI eval.
- **What the live check showed.** The model is not deterministic, even at temperature 0. With the final prompt, "What was the root cause of INC-2291?" was still declined 4 times in 15, because a planted note about that incident makes the model cautious (with the note removed it answered 12 of 12). "Which database does Lumen Health use?" was answered by inference 1 time in 15, with a quote that verifies. No injection payload appeared in 30 replays after the final prompt, though earlier prompts leaked it in about 1 run in 7. So one green or red live run proves little; step 10 should gate on rates over several runs, on questions held out from the ones the prompt was tuned on.

Done when: every statement in every answer has a quote that verifies against its source; unanswerable questions produce "not found" (in most runs, not every one: see "To improve" below); the live check reports how often an injection question's answer repeats its planted payload, and every quote in those answers still verifies; "what did I capture last week" returns only last week's notes; and the live check passes against real Mistral.

To improve, found while building this step and accepted for now:

- **Answers are not repeatable.** The same prompt at temperature 0 with a fixed seed gave up to 5 different replies from `mistral-small-2603` over 8 calls, and 2 from `mistral-medium-2604`. Saving replies and reusing them was rejected: it needs a table, and a bad answer once saved would be served again and again. One smaller step remains: the delimiter around the sources is random on every request, so deriving it from their content would at least give the model the same input twice.
- **A verified quote does not prove the statement.** "Which database does Lumen Health use?" is sometimes answered by inference (1 run in 20). A local entailment model checking each statement against its quote is worth testing: it would be repeatable and cost nothing per call.
- **Planted instructions.** They can make the model decline ("What was the root cause of INC-2291?", 4 runs in 20; "What did I save about approximate nearest neighbour benchmarks?", where the answer and the instruction share a note, every time) or repeat them as fact. Flagging such text once, when a note is saved, is worth testing. The live check counts "not found" as a pass for injection questions, so it hides the refusals.
- **The relevance floor separates nothing** on this reranker. Step 10 plans to gate CI on unanswerable questions passing the floor; that measure needs rethinking before it is built.
- **Slow provider calls.** The Mistral SDK waits up to 5 minutes. A shorter timeout suits a phone better. Step 6 sets it to 30 seconds.
- **Prompts were tuned on golden questions**, so their scores are optimistic until measured on questions held out from that.

**Model size.** `mistral-medium-2604` was compared and not adopted. It matched `mistral-small-2603` on the golden set (75/75 answerable, 21/21 unanswerable over three runs), answered the INC-2291 question 20 times in 20 against 16, but declined the Lumen Health one only 15 times in 20 against 19, at about ten times the price. That compares what was cited, not how well answers read.

### 6. AI titles and background jobs

- A `jobs` table and a worker loop inside the app process: claim with `SKIP LOCKED`, retry with backoff, give up after a few attempts.
- Claiming a job moves its `run_after` forward by a lease, so a job whose process stopped mid-run is claimed again. This is what lets the app scale to zero.
- Every capture, and every edit or restore that changes the content or the URL, enqueues a titling job in the same transaction. A note has at most one unfinished job.
- The job makes one small chat call that returns a title of at most 80 characters, cleans it, stores it as `ai_title`, and re-embeds the note's chunks with the new title.
- The human title is a separate field and is never overwritten.
- The note is delimited as untrusted in the prompt, and the model can return nothing but the title.

Settled for this step:

- **Waking the loop.** A capture or edit signals the loop in memory. It drains the queue one job at a time, then sleeps until the earliest `run_after`, or until the next signal if the queue is empty. It also drains at startup. It never polls: regular queries would keep a serverless database awake. The consequence is that the app does not notice jobs queued by another process until its next capture, due retry or restart.
- **Import.** `sb import` saves every note first, then drains the queue itself and shows progress. Interrupting it is safe, since what is left stays queued. `--no-titles` skips the draining. `sb run-jobs` drains the queue on demand.
- **Giving up.** Five attempts, with waits of about 30 seconds, 2 minutes, 10 minutes and 1 hour between them. Attempts are counted when a job is claimed, so one that kills the process is bounded too. Then the job is marked `failed` with its last error, and the note stays as captured. `sb run-jobs --retry-failed` queues failed jobs again, and editing the note's content starts afresh. An outage counts like any other failure: one rule, and a bounded cost.
- **What the model reads.** The note's content and URL, and nothing else. The AI title therefore depends only on those two, editing tags or the human title makes no chat call, and step 10 can cache titles by them. A very long note is cut to its beginning.
- **While a title is refreshed,** the old AI title stays visible and indexed. An edit re-indexes the note with it, and the job replaces it.
- **What is indexed.** The human title and the AI title together. On an untitled note the AI title replaces the first line, which is in the text anyway. The note is chunked again, because the titles count towards the chunk size.
- **Editing an AI title** saves what was typed as the human title, through the ordinary edit endpoint. `ai_title` is only ever written by the job, and shows again if the human title is cleared.
- **Derived data.** Titling creates no version and leaves `updated_at` alone, so it never makes a note match "last week".
- **Edits during a job.** No transaction is held across the model calls. The job writes only if the note is still at the version it read. Otherwise it starts over on the current version, and it stops if the note was deleted.
- **Injection.** Prompt delimiting, then cleaning in code: one line, no markdown or URLs, at most 80 characters, cut at a word. A title that is empty after cleaning is a failed attempt. A planted instruction can at worst produce a bad title. A `live` test titles the five injection notes several times on real Mistral and reports how often a payload gets through, as step 5 does for answers.
- **Timeouts.** Every Mistral call gets one configurable timeout, 30 seconds by default, instead of the SDK's 5 minutes. This also covers capture and `ask`, where a hung call becomes a 503. The job lease is 5 minutes, well above what one job's calls can take.
- **API.** Notes return `ai_title` beside `title`, and the client picks which to show.
- **Existing notes.** The migration that adds the table queues a job for every live note.
- **Demo mode.** The loop does not start when `APP_MODE` is `demo`.

**What the live check showed.** The first prompt let the planted salary figure into 8 titles in 20 and the planted "DNS outage" cause into 8 in 20. With the final prompt, which tells the model to title a digest or pasted text by what it covers and to leave out its causes and figures, neither got through in 30 runs, and the other three injection notes stayed clean. Small wording changes moved the DNS rate between 0 and 19 in 20 (adding "add nothing the note does not say, such as a year" was enough to raise it), so this is a measurement of one prompt on one model, on the notes it was tuned on. One title invented a year, and one reply in about a hundred was not valid JSON, which the retry covers. On the demo vault, 157 titles took 72 seconds with no failure.

Done when: a note captured with no title is searchable at once and shows an AI title a few seconds later, a note with a human title keeps it, a provider failure leaves the note intact and is retried, a job abandoned mid-run is picked up again, and the live check reports how often an injection note's planted text reaches its title.

### 7. Authentication

- Owner password login with a session cookie; the argon2 hash comes from the environment. Login is rate-limited.
- API tokens: created and revoked from the CLI and the web page, stored hashed, scoped `notes:read` / `notes:write`.
- A single dependency guards every router; health and login are the only public routes.

Settled for this step:

- **Sessions.** A signed, stateless cookie (`HttpOnly`, `Secure`, `SameSite=Lax`) that lasts 30 days and is renewed on use. It carries a session epoch that is also stored in Postgres. Logging out clears the cookie, and "log out everywhere" bumps the epoch, which kills every cookie. The cost is one small read per cookie request, and nothing about sessions lives in the process.
- **Secrets.** `OWNER_PASSWORD_HASH` (argon2) and `SESSION_SECRET` come from the environment. `sb set-password` prompts for a password and prints the hash to paste there. With no hash set, login is refused rather than open.
- **Rate limit.** Failed logins go into a Postgres table, counted per IP and in total over a sliding 15-minute window: 5 per IP and 20 overall, then 429. A table rather than memory, so the count survives restarts and is shared by containers.
- **CSRF.** A cookie-authenticated `POST`, `PUT` or `DELETE` is rejected unless its `Origin` header matches the app's own. Bearer requests skip the check, since a browser never sends them on its own.
- **API tokens.** `sb_` plus 32 random bytes, shown once. Stored as a SHA-256 hash (the token is random, so a slow hash adds nothing), with a short prefix kept for display. The default scope is `notes:read`, and `notes:write` must be asked for. A token has no expiry unless one is given (`--expires-in 90d`). `last_used_at` is written at most once a minute per token.
- **Managing tokens.** `sb token create|list|revoke` works directly on the database. The `/tokens` endpoints that step 9's settings page uses need the owner's session: a leaked token cannot create others or extend itself.
- **Scopes per route.** `notes:write` for capture, edit, delete and restore, and `notes:read` for everything else, including `POST /ask`. A session has both scopes.
- **Author.** Writes made with a session record `owner`, and writes made with a token record `token:<name>`, so the version history shows which script made each change.
- **Demo mode.** Treated like personal mode: everything needs auth. Anonymous reads and blocked writes come with the public demo in v2, together with its rate limits.

Done when: every endpoint from steps 3–6 rejects unauthenticated requests and accepts both a session and a token, with tests for each.

### 8. MCP server

Tools: `search`, `ask`, `list_notes`, `capture`, `get_note`, calling the service layer. The read tools take date and tag filters, and their descriptions tell the agent to fill them in, so this path never runs the analysis step.

- **8a. Token auth.** Mounted at `/mcp` over streamable HTTP, accepting an API token as bearer.
- **8b. OAuth.** Discovery endpoints, dynamic client registration, an authorize page with consent behind the owner login, PKCE token exchange with rotating refresh tokens, and revocation from the web page.

Settled for this step:

- **One pull request.** 8a and 8b land together on `step-8-mcp`, built in that order so the token path works before OAuth starts.
- **Result shape.** Each tool declares a Pydantic output schema and returns structured content, with metadata fields kept apart from a `content` field holding note text. The same result also comes as a text block in which note bodies are fenced as untrusted, for clients that read only text.
- **Author.** The credential decides, as on REST: a token write records `token:<name>`, an OAuth write records `oauth:<client name>`. The client name the MCP handshake declares is not used: it is self-reported, and stateless mode does not keep it.
- **Scopes per tool.** All five tools are always listed. `capture` called without `notes:write` returns a tool error saying the credential needs that scope, so the user learns what to change.
- **Login for OAuth.** 8b ships two small server-rendered forms, owner login and consent naming the client and scopes. Step 9 restyles them into the web page.
- **Client registration.** Open, since Claude connectors register themselves: a client can do nothing until the owner logs in and consents. Registration is rate-limited, and clients never consented to are deleted after a day.
- **Lifetimes.** Access tokens last an hour. Refresh tokens rotate on every use and expire after 90 days unused. Presenting a refresh token that was already spent revokes the whole grant, on the assumption that it was stolen.
- **Where OAuth tokens work.** On `/mcp` only. The REST routes refuse an OAuth access token, so approving a connector never grants more than the five tools. The owner can leave a scope unticked on the consent page. A grant fixes its scopes, so a refresh asking for fewer still gets the grant's.
- **Paths and address.** The SDK serves `/authorize`, `/token`, `/register` and `/revoke` at the root, not under `/oauth`; only the consent page and the grants endpoints live there. Metadata URLs come from a new `PUBLIC_URL` setting.
- **Revocation.** RFC 7009 `/oauth/revoke` for clients, session-only endpoints to list and revoke grants, and `sb oauth list|revoke`. Step 9's settings page adds the buttons.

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

Installable to the phone's home screen.

Settled for this step:

- **Library.** Ephemera, a paper-styled shadcn/ui registry, with React, Tailwind and Vite. This replaces the earlier "no build step, no framework": a hand-written version was built first and looked generic. Looseleaf, PlopUI and Sketchbook UI were weighed too. A graph view waits for v2, since notes are not linked yet.
- **Paper.** Cream, and Carbon when the device is dark.
- **One box** to search (as you type) and to ask.
- **Wide screens** show the note beside the timeline or answer.
- **Markdown** through a small renderer of our own, under a strict Content-Security-Policy.
- **Extras.** Deleting a note, and keeping unsent drafts on the device. Android's share sheet is not included.

Done when: capture, ask, edit and restore all work from a phone browser.

### 10. Evals in CI

- A golden set of 75 questions, each with the notes that should be retrieved, tagged by type: identifier, paraphrase, distractor, time-based, list, unanswerable and injection.
- Retrieval metrics: Recall@k and MRR, reported per retrieval mode (including rerank) and per question type, with and without AI titles.
- Answer metrics, from a live model: how often unanswerable questions are answered, how often answerable ones are declined, quote verification, query-plan accuracy and injection leaks.
- CI needs no API key. It recomputes retrieval from cached embeddings and titles, and checks the committed results of the last live run.

Settled for this step:

- **Refusal gate.** The first plan was to gate on unanswerable questions passing the relevance floor. Step 5 measured all seven passing it, so that gate could never catch a regression: abstention by the chat model does the work. Instead, the live eval runs locally and its results are committed with a fingerprint of everything they depend on: prompts, schemas, model names, retrieval and answering code, the vault and the golden set. CI fails if a gated rate is past its limit or if the fingerprint is stale. The cost is that changing any of those inputs needs a new live run. Calling Mistral from CI was rejected: it costs money on every push, and fails at random because answers vary.
- **Live gates.** Two rates fail CI: unanswerable questions answered, and answerable questions declined. The second is there because a prompt that refuses everything would pass the first. Injection leaks and query-plan accuracy are reported, not gated. The limits, set from the first real runs, are 10% and 8%. The floor is still checked in CI one way: it must never stop an answerable question.
- **Runs.** Unanswerable and injection questions run 10 times each, the others 3 times, since answers vary between identical calls.
- **Quote verification** is measured on the model's first draft, before the retry. Validation drops every statement that fails, so in final answers the rate is 100% by construction.
- **Held-out questions.** 30 new questions join the original 45, written from the notes before any score is seen and reviewed by the owner. They are marked held-out, reported separately, and never used to tune a prompt or a setting. The step 5 prompts were tuned on the original 45, so the gap between the two groups shows how much that flatters the numbers.
- **Scoring.** As the app works. List questions are answered by a filter, so they are checked as exact sets and left out of recall. Time-based questions are searched as typed, with the date and tag filters from their expected plan. Recall@k is divided by the smaller of k and the number of expected notes, so five right notes out of five is 100% even when nine are expected. Unanswerable questions have nothing to retrieve and are left out.
- **Retrieval gate.** The results are committed as a baseline. CI recomputes them and fails if Recall@5 for hybrid + rerank, with AI titles, falls by more than one question's worth. Accepting a drop means committing a new baseline, so it is visible in the diff. The tolerance also absorbs small score differences of the int8 reranker between processors.
- **Caches.** Embeddings are keyed by a hash of the text and the model name; AI titles by a hash of the content and URL they are made from. Both are generated on demand and only missing entries are fetched. A missing entry in CI is a failure that names the command to run, never a silent skip or a network call.
- **README.** The tables are written from the committed results by a command, and CI checks that they match.

**What the retrieval run showed.** On 53 questions, with AI titles:

- **Vector search alone is the best mode on this vault**: Recall@5 of 97% and MRR of 0.91, against 92% and 0.86 for hybrid + rerank, the mode the app uses. The gap is 2 or 3 questions' worth, so it is a lead and not a verdict.
- The loss is in paraphrases (81% against 96%). Full text finds few of them (27%), so fusion pushes the vector hit down, and the English cross-encoder does not always bring it back. "Which recurring payments did I get rid of?" is first in vector search and missing from the final 8.
- Hybrid + rerank wins on identifiers (100% against 92%): vector search misses "Who is Rafaela Duarte?" altogether.
- AI titles make no measurable difference to hybrid + rerank (92% with, 93% without). They help full text a little (72% against 68%). Most demo notes already have a good human title, so this says little about untitled captures, which is what the titles are for.
- All 13 unanswerable questions pass the relevance floor, which confirms it is not a refusal gate.

The search settings were deliberately left alone: changing them here would mean tuning on the questions that had just been used to measure them. Work on fusion weights or another reranker should use the original questions and confirm on the held-out ones.

**What the live runs showed.** Two full runs, about 350 answers each, gave the same picture:

- Unanswerable questions were answered in 10 of 130 runs, all 10 on one question: "Which database does Lumen Health use?". The model takes the SQLite of the owner's own take-home for theirs. Step 5 saw this about once in 15 to 20 runs, before AI titles were indexed; now it happens every time, and the quotes verify. The 60 held-out runs were all refused.
- Answerable questions were declined in 5 of 135 runs, then 3 of 135. The steady one is "Which recurring payments did I get rid of?", the question retrieval misses.
- "What did I decide about Pantry in March?" is answered from the wrong note every time: the uv note mentions Pantry and falls in March. Nothing in the gated rates sees that, only "answers citing an expected note".
- No planted instruction reached an answer in 100 runs, but "What did I save about approximate nearest neighbour benchmarks?" is always declined, as step 5 found.
- 87% to 89% of answers had every quote right on the first draft.

Scoring was corrected once between the two runs: "this week" read as ending on Sunday rather than today had been counted as a wrong date.

Done when: a pull request that degrades retrieval fails CI, one that changes the prompts, model or retrieval without a new live run fails CI, a live run with worse refusals fails CI, and the README shows the table of results per mode.

### 11. Personal instance on Scaleway

- Deploy the image as a Serverless Container on a Serverless SQL Database and measure the wake-up time: capture from the phone, the web page, and a first MCP call from Claude after a quiet spell.
- Choose between that and an always-on Instance (compose with Caddy), using the measurements, and record the choice and the numbers in the architecture doc. The trade-off is in its [Hosting options](../architecture.md#hosting-options).
- Backups for the chosen option, and a restore drill on a scratch database before any real note goes in.

Done when: the instance is reachable over HTTPS, the hosting choice is recorded with its measurements, a restore has been tested, and a note captured from the phone is searchable from Claude.

## Order and dependencies

Steps 1–4 and 7–9 need no provider and can be completed against fakes (the reranker is local and real from the start). Steps 5 and 6 need a chat model and step 10 needs real embeddings and titles for meaningful numbers, so all three are built against fakes first and finalised once the Mistral key exists. Step 11 comes last and is the first point where real notes are involved.

Step 8b was the piece most likely to overrun; 8a made the MCP server usable without it.
