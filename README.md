# Second Brain

An AI-native second brain: capture a note in one gesture, and let agents classify it, link it, and serve the right information back at the right time, with evals that prove the answers and suggestions are good.

> Status: planning. No code yet.

## Plans

- [MVP](docs/plans/mvp.md): text/markdown capture, hybrid retrieval (FTS + pgvector + RRF), sourced answers through a LangGraph graph, MCP server, FastAPI, a small eval harness in CI, Docker.
- [v2](docs/plans/v2.md): voice capture, agent suggestions (PARA, links, tasks), Cockpit integration, Langfuse observability, full eval harness, cloud deployment.

## Data

The public repo only ever contains an invented demo vault, used for the demo and the eval set. Real notes live in a separate private location and are never committed here.
