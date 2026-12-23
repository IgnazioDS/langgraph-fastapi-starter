from unittest.mock import patch

import psycopg2
from httpx import ASGITransport, AsyncClient

from app import __version__
from app.main import create_app


async def test_health_is_public(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


async def test_readiness_is_public(client: AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_probes_accept_head(client: AsyncClient) -> None:
    for path in ("/health", "/health/ready"):
        assert (await client.head(path)).status_code == 200


async def test_database_outage(client: AsyncClient, user_key_header: dict[str, str]) -> None:
    error = psycopg2.OperationalError("connection to 10.0.0.5 refused")
    with patch("app.routers.health.db_conn", side_effect=error):
        ready = await client.get("/health/ready")
        detailed = await client.get("/health/detailed", headers=user_key_header)
    assert (ready.status_code, ready.json()) == (503, {"status": "degraded"})
    assert detailed.status_code == 503
    assert detailed.json()["database"] == "error"
    assert "10.0.0.5" not in detailed.text

    with patch("app.services.api_key_service.db_conn", side_effect=error):
        response = await client.get("/v1/keys", headers=user_key_header)
    assert response.status_code == 503
    assert response.json()["code"] == "DATABASE_UNAVAILABLE"


async def test_detailed_health(client: AsyncClient, user_key_header: dict[str, str]) -> None:
    body = (await client.get("/health/detailed", headers=user_key_header)).json()
    assert (body["status"], body["database"], body["graph"]) == ("ok", "ok", "ok")
    assert set(body["checks"]) == {"database", "graph"}

    response = await client.get("/health/detailed")
    assert response.status_code == 401


async def test_public_routes_work_behind_a_root_path() -> None:
    transport = ASGITransport(app=create_app(), root_path="/api")
    async with AsyncClient(transport=transport, base_url="http://test") as prefixed:
        assert (await prefixed.get("/api/health")).status_code == 200
        assert (await prefixed.get("/api/v1/keys")).status_code == 401
