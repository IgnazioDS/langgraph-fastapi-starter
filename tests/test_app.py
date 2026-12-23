"""Behaviour shared by every route: error envelopes, request IDs, OpenAPI, and settings."""

import json
import logging
import sys

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import AppConfig, config
from app.db.connection import close_pool, init_pool
from app.graph import graph
from app.main import create_app
from app.middleware.logging import (
    _JsonFormatter,
    _request_id,
    _setup_logging,
    _TextFormatter,
)


async def test_unknown_route_uses_error_envelope(
    client: AsyncClient, user_key_header: dict[str, str]
) -> None:
    response = await client.get("/nope", headers=user_key_header)
    assert response.status_code == 404
    assert response.json() == {
        "code": "HTTP_ERROR",
        "message": "Not Found",
        "request_id": response.headers["X-Request-ID"],
        "details": None,
    }


async def test_validation_error_names_the_field(
    client: AsyncClient, user_key_header: dict[str, str]
) -> None:
    response = await client.post(
        "/v1/agent/run", json={"session_id": "", "message": "x"}, headers=user_key_header
    )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert [d["field"] for d in body["details"]] == ["body.session_id"]


async def test_openapi_documents_bearer_auth(client: AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()
    assert spec["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    assert spec["paths"]["/v1/agent/run"]["post"]["security"] == [{"HTTPBearer": []}]


async def test_lifespan_makes_the_app_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """The other tests initialize resources in conftest, so check the real startup here."""
    close_pool()
    monkeypatch.setattr(graph, "_graph", None)
    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            assert (await ac.get("/health/ready")).status_code == 503
            async with app.router.lifespan_context(app):
                assert (await ac.get("/health/ready")).json() == {"status": "ok"}
            assert (await ac.get("/health/ready")).status_code == 503
    finally:
        init_pool()


async def test_production_hides_the_api_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "app_env", "production")
    async with AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test"
    ) as ac:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert (await ac.get(path)).status_code == 404


@pytest.mark.parametrize(("log_format", "is_json"), [("json", True), ("text", False)])
def test_setup_logging_uses_log_format(
    monkeypatch: pytest.MonkeyPatch, log_format: str, is_json: bool
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(config, "log_format", log_format)
    level = root.level
    try:
        _setup_logging()
        [handler] = root.handlers
        assert isinstance(handler.formatter, _JsonFormatter) is is_json
    finally:
        root.setLevel(level)


async def test_text_logs_show_extra_fields_and_request_id(monkeypatch: pytest.MonkeyPatch) -> None:
    record = logging.makeLogRecord({"msg": "agent_step", "levelname": "INFO", "step": "model"})
    token = _request_id.set("r1")
    try:
        assert _TextFormatter().format(record).endswith("INFO agent_step request_id=r1 step=model")
    finally:
        _request_id.reset(token)


def _settings(**values: object) -> AppConfig:
    return AppConfig(_env_file=None, openai_api_key="x", **values)  # type: ignore[call-arg]


def test_database_url_escapes_special_characters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = _settings(
        postgres_password="p@ss/w%rd", postgres_host="db", postgres_port=1, postgres_db="d"
    )
    assert settings.database_url == "postgresql://agent:p%40ss%2Fw%25rd@db:1/d"
    assert settings.sqlalchemy_url == "postgresql+psycopg2://agent:p%40ss%2Fw%25rd@db:1/d"


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+psycopg2"])
def test_database_url_accepts_common_schemes(
    monkeypatch: pytest.MonkeyPatch, scheme: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"{scheme}://u:p@h/d")
    assert _settings(postgres_password="x").database_url == "postgresql://u:p@h/d"


def test_json_logs_include_extras_and_exceptions() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord("a", logging.ERROR, "f", 1, "event", None, sys.exc_info())
    record.request_id = "r1"
    record.unserializable = object()
    payload = json.loads(_JsonFormatter().format(record))
    assert (payload["event"], payload["request_id"]) == ("event", "r1")
    assert "ValueError: boom" in payload["exc_info"]
