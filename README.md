<div align="center">

<img src="docs/assets/social-preview.png" alt="LangGraph FastAPI Starter — a serious backend for AI agents" width="100%">

# LangGraph FastAPI Starter

### Ship a real AI agent API — not another notebook demo.

A lean, open-source, production-shaped Python backend for **LangGraph agents** with **FastAPI**, **PostgreSQL + pgvector**, API-key auth, persistent conversations, answers from your own documents, Docker, migrations, and tests.

[![CI](https://github.com/IgnazioDS/langgraph-fastapi-starter/actions/workflows/ci.yml/badge.svg)](https://github.com/IgnazioDS/langgraph-fastapi-starter/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/IgnazioDS/langgraph-fastapi-starter?display_name=tag)](https://github.com/IgnazioDS/langgraph-fastapi-starter/releases)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![GitHub stars](https://img.shields.io/github/stars/IgnazioDS/langgraph-fastapi-starter?style=social)](https://github.com/IgnazioDS/langgraph-fastapi-starter/stargazers)

[Quickstart](#quickstart) · [What you get](#what-you-get) · [Architecture](#architecture) · [Build your agent](#build-your-own-agent) · [API](#api-reference)

</div>

> Built for AI engineers turning a graph prototype into a durable REST API. Keep the backend plumbing, replace four small graph files, and focus on the behavior that makes your agent unique.

<img src="docs/assets/demo.svg" alt="Terminal recording: make ingest loads 10 documents, the agent answers that a zipper repair costs 25 euros and takes about 2 weeks, and make eval passes 10 of 10 questions" width="100%">

<sub>Real output from 0.3.0, with waits shortened. The models are Qwen3.5 2B and the embeddings built into macOS, both running on a laptop and connected through <code>OPENAI_BASE_URL</code>. Answers depend on the models you choose, so check yours with <code>make eval</code>.</sub>

Use it as the starting point for a RAG assistant, internal copilot, support agent, research workflow, or AI SaaS backend.

## Why this starter exists

Most agent tutorials stop at `graph.invoke()`. Real products still need authentication, tenant isolation, conversation history, migrations, health checks, structured errors, logs, containers, and a testable service boundary.

This repository provides that missing backend layer without turning it into a framework:

- **Small enough to understand:** the agent lives in four focused files.
- **Serious enough to extend:** auth, persistence, migrations, logging, CI, and tests are already wired.
- **Deliberately boring infrastructure:** one PostgreSQL database, explicit SQL, and no hidden runtime magic.
- **Honest about scope:** no UI, billing, background queue, or observability vendor is forced on you.

## Quickstart

### 1. Clone and configure

```bash
git clone https://github.com/IgnazioDS/langgraph-fastapi-starter.git
cd langgraph-fastapi-starter
cp .env.example .env
```

Set the two required values in `.env`:

```dotenv
OPENAI_API_KEY=sk-...
POSTGRES_PASSWORD=localdev
```

### 2. Install and boot

You need Python 3.11+, Docker, and preferably [uv](https://docs.astral.sh/uv/), which installs the exact versions CI tests. Without uv, `make install` falls back to pip.

```bash
make install
make up
make migrate
make ingest                                      # Loads the sample files in examples/documents
make create-key NAME="local-dev" ROLE="admin"
make dev
```

To run the API in Docker instead, see [Run everything in Docker](#run-everything-in-docker).

Save the API key printed by `make create-key`. It is an operator key, which manages the keys of every tenant, so give applications a `user` key instead. Then call the agent:

```bash
curl -X POST http://localhost:8000/v1/agent/run \
  -H "Authorization: Bearer <your-api-key>" \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "demo-1",
    "message": "How much is a zipper repair, and how long does it take?"
  }'
```

The answer, 25 euros and about 2 weeks, comes from `examples/documents/warranty.md`. To use your own files, run `make ingest DOCS=path/to/folder`.

Add `"stream": true` to receive the answer token by token. Open [http://localhost:8000/docs](http://localhost:8000/docs) for the interactive OpenAPI UI.

For the shortest clone → customize → run → test path, follow [Build Your First Agent](./docs/build-your-first-agent.md).

## What you get

| Capability | Included implementation |
|---|---|
| Agent orchestration | Explicit LangGraph tool-calling loop with replaceable nodes, state, tools, and edges |
| API | Typed FastAPI routes, Pydantic v2 models, OpenAPI docs, and one error envelope for every failure |
| Streaming | Server-Sent Events from the same endpoint with `"stream": true` |
| Model providers | OpenAI, or any OpenAI-compatible server through `OPENAI_BASE_URL` |
| Conversation memory | Tenant-isolated sessions and message history persisted in PostgreSQL |
| Cost limits | Caps on agent steps, history length, and model call time |
| Answers from your documents | `make ingest` splits, embeds, and stores Markdown and text files per tenant; search combines pgvector and PostgreSQL full-text |
| Answer quality checks | `make eval` asks your real model questions with known answers and scores the replies |
| Visibility | One log line per model and tool call with duration and tokens, linked by request ID; LangSmith traces through environment variables |
| Authentication | Revocable Bearer API keys, admin/user roles, tenant isolation, and hashed storage |
| Operations | Liveness/readiness endpoints, structured JSON logs, a [deployment guide](./docs/deploying.md), non-root Docker image, and Gunicorn |
| Database changes | Reproducible Alembic migrations and parameterized SQL |
| Quality gates | pytest against a real PostgreSQL, Ruff, MyPy strict mode, a lockfile, and CI on the oldest and newest supported dependencies |

### Intentionally not included

Redis, Celery, OAuth, JWT sessions, file storage, billing, feature flags, an admin UI, and a mandatory observability platform. Add the pieces your product proves it needs.

## Architecture

```mermaid
flowchart LR
    Client["Client / product UI"] --> API["FastAPI + Pydantic"]
    API --> Auth["API-key auth + tenant context"]
    Auth --> Service["AgentService"]
    Service --> History[("PostgreSQL<br/>sessions + messages")]
    Service --> Graph["LangGraph runtime"]
    Graph --> LLM["OpenAI chat model"]
    LLM -->|tool call| Tools["LangChain tools"]
    Tools --> LLM
    Graph --> Retrieval["Document retrieval"]
    Retrieval --> Vector[("pgvector<br/>documents")]
    Files["Your .md and .txt files"] -->|make ingest| Vector
```

The request path stays explicit: FastAPI handles transport, middleware establishes identity, the service loads and saves conversation history, and LangGraph owns the agent loop. PostgreSQL remains the only required datastore.

## Build your own agent

You do not need to understand the entire repository before customizing it. Your agent's behavior is concentrated in four files:

| File | Change it to… |
|---|---|
| `app/graph/state.py` | define the state your workflow carries |
| `app/graph/nodes.py` | implement reasoning, retrieval, validation, or routing steps |
| `app/graph/tools.py` | expose your product APIs and data as tools |
| `app/graph/graph.py` | connect nodes, branches, tool loops, and finish conditions |

The included research assistant is intentionally small. Replace it with a support copilot, document analyst, operations agent, lead-qualification workflow, or any domain-specific graph.

## Good fit / not a fit

Choose this starter when you want:

- a Python agent backend your team can read in one sitting;
- LangGraph orchestration behind a conventional REST API;
- persistent multi-turn conversations without adding a second datastore;
- secure-by-default API access and an obvious path to multi-tenancy;
- infrastructure you can replace incrementally instead of framework lock-in.

Choose a larger platform when you already need:

- a visual workflow builder or hosted agent control plane;
- built-in distributed jobs, rate limiting, tracing dashboards, and model fallbacks;
- native multi-provider routing or a production UI out of the box;
- turnkey Kubernetes/Terraform infrastructure.

## Project structure

```text
langgraph-fastapi-starter/
├── app/
│   ├── main.py                  # App factory, lifespan, middleware, routers
│   ├── config.py                # Typed environment configuration
│   ├── graph/                   # ← YOUR AGENT LIVES HERE
│   │   ├── state.py             # Agent state shape
│   │   ├── nodes.py             # Graph node functions
│   │   ├── tools.py             # Agent tools and document search
│   │   ├── embeddings.py        # Text to vectors
│   │   ├── tracing.py           # Logs every model and tool call
│   │   └── graph.py             # Graph assembly and routing
│   ├── routers/                 # Agent, API-key, and health endpoints
│   ├── services/                # Agent execution and key management
│   ├── db/                      # Connection pool and parameterized queries
│   ├── middleware/              # Authentication and structured logging
│   └── models/                  # Pydantic request/response contracts
├── migrations/                  # Alembic schema history
├── scripts/                     # Ingestion, evals, key management, and health check
├── evals/cases.json             # Questions with known answers, for `make eval`
├── examples/documents/          # Sample files of a fictional shop
├── tests/                       # Mirrors app/, runs against a real PostgreSQL
├── docs/                        # First agent, deploying, and releasing
├── docker-compose.yml           # PostgreSQL + pgvector
├── Dockerfile                   # Production image
├── uv.lock                      # Exact dependency versions tested in CI
├── CHANGELOG.md
├── Makefile                     # Supported developer workflows
└── pyproject.toml
```

## API reference

### Run an agent

```http
POST /v1/agent/run
Authorization: Bearer <api-key>
Content-Type: application/json

{
  "session_id": "user-123-session-1",
  "message": "Summarize the latest context and recommend the next action."
}
```

```json
{
  "session_id": "user-123-session-1",
  "response": "Agent response text",
  "run_id": "run_20260402T143022000000",
  "usage": {
    "input_tokens": 142,
    "output_tokens": 87
  }
}
```

#### Streaming

Send `"stream": true` to get Server-Sent Events instead:

```text
event: token
data: {"text":"Agent "}

event: token
data: {"text":"response text"}

event: done
data: {"session_id":"user-123-session-1","response":"Agent response text","run_id":"run_...","usage":{"input_tokens":142,"output_tokens":87}}
```

`done` has the same body as the JSON response. If the run fails, the stream ends with an `error` event instead, carrying the error envelope below. A turn is saved only when it completes, so a failed or disconnected run leaves the session unchanged.

If the model writes text before calling a tool, that text is streamed too. Treat `done.response` as the final answer.

### Errors

Every error has the same shape. `details` is set for `VALIDATION_ERROR` only.

```json
{
  "code": "VALIDATION_ERROR",
  "message": "The request is invalid. See details.",
  "request_id": "3f2a1b4c5d6e7f80",
  "details": [{ "field": "body.session_id", "message": "Field required" }]
}
```

### Get session history

```http
GET /v1/agent/sessions/{session_id}?limit=100
Authorization: Bearer <api-key>
```

Returns the most recent messages, oldest first. `limit` is at most 500. For older messages, repeat the request with `before` set to the returned `next_before`, until that is `null`.

### Create an API key

```http
POST /v1/keys
Authorization: Bearer <admin-key>
Content-Type: application/json

{
  "name": "production-app",
  "role": "user",
  "tenant_id": "customer-123"
}
```

The plaintext key is returned once. Store it securely; it cannot be recovered.

`tenant_id` defaults to the caller's own tenant. Admin keys in the `OPERATOR_TENANT_ID` tenant (`default`) are operators: they create and revoke keys for any tenant. Admin keys in other tenants only manage their own.

### List API keys

```http
GET /v1/keys
Authorization: Bearer <admin-key>
```

### Revoke an API key

```http
DELETE /v1/keys/{key_id}
Authorization: Bearer <admin-key>
```

### Health checks

```http
GET /health            # Public liveness probe
GET /health/ready      # Public readiness probe, 503 when not ready
GET /health/detailed   # Status per dependency, needs an API key
```

## Database schema

The starter creates four application tables:

```sql
api_keys (
  id, key_hash, lookup_hash, name, tenant_id, role,
  created_at, last_used_at, revoked_at
)

agent_sessions (
  id, session_id, tenant_id, created_at, last_active_at, message_count
)

agent_messages (
  id, session_id, tenant_id, role, content, metadata, created_at, seq
)

documents (                      -- One row per chunk
  id, tenant_id, source, chunk_index, content, embedding_model, embedding, created_at,
  keywords                       -- Maintained by PostgreSQL
)
```


## Design decisions

### One datastore first

PostgreSQL stores application data, conversation history, API keys, and—when you add a document table—vectors. This keeps the local and early-production stack understandable. Add Redis or a dedicated vector database when measured constraints justify it.

### Document search by meaning and by keywords

Embeddings find other wordings of a question, but blur names and exact terms. PostgreSQL's full-text search is the opposite. The starter ranks by both and combines the two lists in one query, without another service. Keyword matching is set to English; migration 004 explains how to change the language.

Every search scans one tenant's chunks, so it is exact and works with any embedding model. An HNSW index is faster on large collections but applies the tenant filter after searching, so small tenants can get too few results. Add one when your measurements call for it; migration 003 explains how.

### Explicit SQL over an ORM

The data model is small and the queries are visible. Parameterized SQL keeps behavior predictable and makes it easy to understand exactly what every request does.

### API-key auth as a replaceable boundary

Bearer keys work for service-to-service and early product use cases. The middleware is deliberately isolated so you can swap in JWT or OAuth without rewriting graph or service code.

### LangGraph for the agent loop

LangGraph makes state, conditional branches, and tool cycles visible. This starter persists conversation history in its service layer; it does not claim to configure a LangGraph checkpointer for you.

### One endpoint for JSON and streaming

Both modes run the same graph and save the same data. JSON stays the default because it is easier to integrate and test.

### Migrations, never startup schema mutation

Alembic keeps schema changes explicit, reversible, and auditable. Application startup verifies dependencies but does not create tables behind your back.

### Structured logs from day one

JSON logs and request IDs work with common log platforms without forcing a vendor SDK into the core application.

## Configuration

```bash
# Required
OPENAI_API_KEY=sk-...
POSTGRES_PASSWORD=localdev

# Database defaults
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=agentdb
POSTGRES_USER=agent
# DATABASE_URL=postgresql://...  # Overrides POSTGRES_*, for the app and migrations
DATABASE_POOL_SIZE=10            # Per worker process
DATABASE_POOL_TIMEOUT=10         # Seconds to wait for a free connection

# Models
LLM_MODEL=gpt-4o-mini
LLM_TIMEOUT=60                   # Seconds per model call
# OPENAI_BASE_URL=http://localhost:11434/v1   # Any OpenAI-compatible server
EMBEDDING_MODEL=text-embedding-3-small

# Limits
AGENT_RECURSION_LIMIT=25        # Graph steps per run
AGENT_HISTORY_LIMIT=50          # Most recent messages sent to the model

# Auth
OPERATOR_TENANT_ID=default      # Its admin keys manage every tenant

# Optional integrations
TAVILY_API_KEY=                 # Enables the web_search tool

# Application
APP_ENV=development             # development | production
LOG_LEVEL=INFO
LOG_FORMAT=text                 # text | json (default when unset)
```

## Common extensions

### Add a tool

Decorate a function with `@tool` in `app/graph/tools.py`, then add it to `TOOLS`. The model receives the updated tool set the next time the graph is initialized.

### Add a graph node

Implement the node in `app/graph/nodes.py`, register it in `app/graph/graph.py`, then connect it with a direct or conditional edge.

### Answer from your own documents

```bash
make ingest DOCS=handbook                 # A folder or a single file, .md and .txt
make ingest DOCS=handbook TENANT=acme     # Only visible to that tenant
make ingest DOCS=handbook PRUNE=1         # Also forget files you deleted
```

Documents are named by their path from the working directory, such as `handbook/returns.md`, and the agent cites that name. For files elsewhere, set `ROOT`, as in `make ingest DOCS=/srv/handbook ROOT=/srv`. Hidden files are skipped.

Run it again after editing files: only changed ones are embedded again. After changing `EMBEDDING_MODEL`, ingest everything again, because vectors from different models cannot be compared.

To support other formats or change how text is split, edit `app/services/document_service.py`.

### Check the quality of answers

`make eval` ingests the sample documents into a separate `_evals` tenant, asks your real model every question in `evals/cases.json`, and fails if an answer lacks the expected facts or its source was not found. Replace the cases and documents with your own. Answers are matched by phrase, so ask for specific facts, not yes or no, and use clearly more documents than the five chunks one search returns. Run it after changing a prompt, a model, or the splitting.

### See what the agent does

Every step is logged with its duration, linked to the request by `request_id`. Prompts and answers are never logged.

```text
12:04:31 INFO agent_step request_id=3f2a1b4c run_id=run_... tenant_id=default step=retrieve status=ok duration_ms=180 documents=3
12:04:32 INFO agent_step request_id=3f2a1b4c run_id=run_... tenant_id=default step=model status=ok duration_ms=910 input_tokens=612 output_tokens=48
```

For full traces in LangSmith, set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` in the environment of the process, not only in `.env`. LangSmith receives prompts and answers. To send steps elsewhere, edit `app/graph/tracing.py`.

### Run everything in Docker

```bash
make up-all
docker compose --profile app run --rm -v "$PWD/examples:/app/examples:ro" api \
  python scripts/ingest_documents.py --path examples/documents
docker compose exec api python scripts/create_api_key.py --name local-dev --role admin
```

### Add a database table

```bash
alembic revision -m "add_your_table"
# Edit the generated migration
alembic upgrade head
```

Keep parameterized queries in `app/db/queries.py` and non-trivial business logic in `app/services/`.

### Add an endpoint

Create the route in `app/routers/`, define its request/response contract in `app/models/`, and move reusable logic into a service.

## Production notes

The included Dockerfile runs Gunicorn with Uvicorn workers. Before a real deployment:

- run `alembic upgrade head` as a pre-deploy step;
- set `APP_ENV=production` to disable interactive API docs;
- point liveness probes at `/health` and readiness probes at `/health/ready`;
- put the service behind TLS and a trusted reverse proxy;
- set the worker count with `WEB_CONCURRENCY`, and keep workers × `DATABASE_POOL_SIZE` below the PostgreSQL connection limit;
- replace or extend the auth layer for your product's identity model;
- add rate limiting, backups, and secret management appropriate to your environment.

```bash
gunicorn app.main:app \
  --workers 4 \
  --worker-class uvicorn.workers.UvicornWorker \
  --bind 0.0.0.0:8000
```

## Roadmap

- Optional LangGraph PostgreSQL checkpointer
- PDF and HTML ingestion
- Adapters for model providers without an OpenAI-compatible API
- Deployment recipes for specific cloud platforms

Have a strong use case for one of these? Start a [GitHub Discussion](https://github.com/IgnazioDS/langgraph-fastapi-starter/discussions).

## Contributing

Bug fixes, focused features, documentation improvements, and deployment recipes are welcome. Read [CONTRIBUTING.md](./CONTRIBUTING.md) before opening a pull request, and use [Discussions](https://github.com/IgnazioDS/langgraph-fastapi-starter/discussions) for larger design proposals.

## License

Released under the [MIT License](./LICENSE). Use it, fork it, modify it, and ship it.

## Support the project

If this starter saves you backend work:

1. [Use the template](https://github.com/IgnazioDS/langgraph-fastapi-starter/generate) for your next agent.
2. [Star the repository](https://github.com/IgnazioDS/langgraph-fastapi-starter) so more builders can find it.
3. Share what you built in [Discussions](https://github.com/IgnazioDS/langgraph-fastapi-starter/discussions).

Questions and architecture ideas belong in [Discussions](https://github.com/IgnazioDS/langgraph-fastapi-starter/discussions); reproducible bugs belong in [Issues](https://github.com/IgnazioDS/langgraph-fastapi-starter/issues).

---

**Stack:** Python 3.11+ · FastAPI · LangGraph · LangChain · OpenAI · PostgreSQL · pgvector · Alembic · Pydantic v2 · Docker · pytest · Ruff · MyPy
