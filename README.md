# Second Brain

An AI-native second brain: capture a note in one gesture, and let agents classify it, link it, and serve the right information back at the right time, with evals that prove the answers and suggestions are good.

> Status: planning. No code yet.

## Design

- [Product](docs/product.md): what it is for its user, what goes in, AI titles, the web page.
- [Architecture](docs/architecture.md): the decisions, components, data model, auth and deployment.
- [MVP](docs/plans/mvp.md): capture of thoughts, notes and links with AI titles and version history, hybrid retrieval (FTS + pgvector + RRF) with a local reranker, answers with verified quotes through a LangGraph graph, authenticated FastAPI and MCP server (OAuth), a small eval harness in CI, Docker, a personal instance on Scaleway.
- [v2](docs/plans/v2.md): voice capture, link fetching and richer enrichment, conversation, agent suggestions (PARA, links, tasks), Cockpit integration, Langfuse observability, full eval harness, a second model provider, Terraform and the public demo.

Models come from the Mistral API; hosting is on Scaleway.

## Data

The public repo only ever contains an invented demo vault, used for the demo and the eval set. Real notes live only in the database of a private instance and are never committed here.
