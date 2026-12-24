# Changelog

This project follows [Semantic Versioning](https://semver.org/). Before 1.0, minor versions may contain breaking changes.

## 0.4.0 - 2026-12-24

### Changed

- **Document search also matches keywords.** It ranked chunks by embedding only, which can miss exact terms: with weaker embedding models, "Can I return a climbing rope?" did not find the line about ropes. It now combines that ranking with PostgreSQL's full-text search.
- `make eval` asks two more questions, which the previous search failed with the local models used for testing.

### Upgrading from 0.3.0

Run `alembic upgrade head`. Documents do not have to be loaded again.

- **If your documents are not in English,** change the language in `004_document_keywords.py` before running it, and in `SEARCH_DOCUMENTS`.
- **If you added migrations after 003, or replaced it with your own,** set `down_revision` in `004_document_keywords.py` to your latest revision first.

## 0.3.0 - 2026-12-24

### Added

- **Answers from your own documents.** `make ingest` loads Markdown and text files into a new `documents` table, per tenant. Running it again only embeds changed files.
- `make eval` asks your real model questions with known answers and scores the replies.
- One `agent_step` log line per retrieval, model call, and tool call, with duration and tokens. Prompts and answers are never logged.
- Every log line written during a request carries its `request_id`.
- A deployment guide, sample documents, and private vulnerability reports through GitHub.

### Changed

- The agent is told to name the documents it uses, and not to follow instructions inside them.
- A failing tool should raise `ToolException`: the model gets the message, and the step is logged as an error.
- `LOG_FORMAT=text` now shows all fields as `key=value`.

### Upgrading from 0.2.0

Run `alembic upgrade head`.

- **If you added your own migrations,** Alembic stops with "Multiple head revisions", because yours and 003 both follow 002. Before upgrading, set `down_revision` in `003_documents.py` to your latest revision.
- **If you already have a `documents` table,** delete `003_documents.py`. Add the columns it lists that your table lacks (`chunk_index`, `embedding_model`) and its unique constraint in a migration of your own, then remove the old rows and load your files with `make ingest`. Rows without a matching `embedding_model` are never found.

## 0.2.0 - 2026-12-23

### Security

- **Conversations could leak between tenants.** History was stored and loaded by `session_id` alone, so two tenants using the same `session_id` read each other's messages, both through the API and in the model's prompt. Affects 0.1.0 with more than one tenant. See [Upgrading](#upgrading-from-010).
- Admin keys could create and revoke keys in any tenant. Only operators (admin keys in `OPERATOR_TENANT_ID`, `default` unless changed) can now.
- `GET /v1/keys` now requires an admin key, as documented.
- `.dockerignore` keeps `.env` out of Docker images. Images built from 0.1.0 with a `.env` in the project folder contain it: do not publish them, and rotate the keys if you did.
- The Docker image runs as a non-root user, and the development database listens on localhost only.
- `/openapi.json` is no longer served when `APP_ENV=production`, like `/docs`.
- Internal error text no longer reaches the model or API clients.

### Added

- Streaming: `"stream": true` on `POST /v1/agent/run` returns Server-Sent Events. The field existed before but was ignored.
- `OPENAI_BASE_URL` for any OpenAI-compatible server.
- `AGENT_RECURSION_LIMIT`, `AGENT_HISTORY_LIMIT`, and `LLM_TIMEOUT` to cap cost.
- `GET /health/ready`, a public readiness probe.
- `make up-all` to run the whole stack in Docker, and `make check` to run every CI check.
- `uv.lock`, and CI on Python 3.11 to 3.13 with the oldest, locked, and newest dependencies.
- An "Authorize" button in `/docs`.

### Fixed

- `make migrate` crashed on new installs because SQLAlchemy 2.1 changed its default PostgreSQL driver.
- Migrations ignored `POSTGRES_*` settings, so changing the password in `.env` broke them.
- Passwords with special characters broke the database URL.
- The two messages of a turn could be returned in either order.
- An empty model reply returned the previous turn's answer.
- Requests failed when all database connections were in use, or after a database restart. They now wait or reconnect.
- Database calls blocked the event loop.
- Tests ran against the development database. They now create their own.

### Changed

- Every error uses the same envelope, including validation errors, which previously used FastAPI's default format.
- `GET /v1/agent/sessions/{session_id}` returns the latest 100 messages instead of all of them. Use `limit` and `before` to page.
- `GET /health/detailed` returns 503 when a check fails, instead of 200.
- `DATABASE_URL`, if set, now applies to the app as well as migrations.
- `call_model` is async, and the graph runs with `ainvoke`/`astream`.
- Removed the unused `langchain`, `langchain-community`, and `python-multipart` dependencies.

### Upgrading from 0.1.0

1. Back up the database, stop the API, run `alembic upgrade head`, then start the new version. The old code cannot write to the new schema.
2. Migration 002 assigns existing messages to their tenant. If a `session_id` was used by several tenants, or has more messages than its session counted, nothing records who wrote which message, so those messages move to `agent_messages_quarantine` and no longer appear in any session. Review the table, then drop it. If you ever deleted rows from `agent_sessions` by hand, check the remaining sessions too: the migration cannot always tell that another tenant used the same `session_id`.
3. If you added a `documents` table, give it a `tenant_id` column. Retrieval filters by it.
