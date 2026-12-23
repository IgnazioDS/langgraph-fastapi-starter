# Deploying

The starter is one container and one PostgreSQL database, so it runs on any platform that offers both. This guide lists what has to be true wherever you deploy.

## 1. Database

Use PostgreSQL 13 or newer with the [pgvector](https://github.com/pgvector/pgvector) extension available. Most managed services offer it. The first migration runs `CREATE EXTENSION`, which some providers only allow for an admin user or after enabling the extension in their console.

Turn on automated backups before you store real conversations.

## 2. Configuration

Set these in your platform's secret store. Never build a `.env` file into the image.

| Variable | Value |
|---|---|
| `APP_ENV` | `production`, which hides the API docs and schema |
| `LOG_FORMAT` | `json` |
| `DATABASE_URL` | The connection URL. Add `?sslmode=require` if the database is reached over a network |
| `POSTGRES_PASSWORD` | Required even with `DATABASE_URL`, which overrides it. Any value works then |
| `OPENAI_API_KEY` | Your key |
| `WEB_CONCURRENCY` | Worker processes. Start with 2 and measure |

Each worker opens up to `DATABASE_POOL_SIZE` connections. Keep instances × `WEB_CONCURRENCY` × `DATABASE_POOL_SIZE` below the connection limit of the database.

## 3. Release

Build the image once and use it for both steps, in this order:

```bash
docker build -t your-registry/agent-api:1.0.0 .
docker run --rm --env-file production.env your-registry/agent-api:1.0.0 alembic upgrade head
docker run -d --env-file production.env -p 8000:8000 your-registry/agent-api:1.0.0
```

Run the migration as a pre-deploy or release step, once per release, not at container start: several instances would race. Then create the first key:

```bash
docker run --rm --env-file production.env your-registry/agent-api:1.0.0 \
  python scripts/create_api_key.py --name operator --role admin
```

That key manages the keys of every tenant. Keep it out of applications and give them `user` keys.

Load your documents the same way, from a machine that has them and can reach the database:

```bash
docker run --rm --env-file production.env -v "$PWD/handbook:/app/handbook:ro" \
  your-registry/agent-api:1.0.0 \
  python scripts/ingest_documents.py --path handbook --tenant-id acme
```

## 4. Traffic

- **Health checks:** liveness on `/health`, readiness on `/health/ready`.
- **TLS:** terminate it at your load balancer or proxy. API keys are sent with every request.
- **Streaming:** the proxy must not buffer responses. The API sends `X-Accel-Buffering: no`, which nginx respects.
- **Timeouts:** set the proxy's idle timeout above `LLM_TIMEOUT`. A stream is silent while the model thinks or a tool runs.
- **Rate limits:** the starter has none. Add them at the proxy, because every request can cost money.

## 5. Check the deployment

```bash
curl -fsS https://your-host/health/ready
curl -N https://your-host/v1/agent/run \
  -H "Authorization: Bearer <user-key>" -H "Content-Type: application/json" \
  -d '{"session_id": "smoke-test", "message": "Hello", "stream": true}'
```

The tokens should arrive one by one. If they arrive all at once, a proxy is buffering.
