"""Test configuration and shared fixtures.

Tests need a running PostgreSQL server (`make up`), and never touch your development data:
they create and migrate a separate database. By default that is POSTGRES_DB plus "_test" on
the configured server. Set TEST_DATABASE_URL to use a different one.
"""

import os
import re
import zlib
from collections.abc import AsyncGenerator, Callable, Generator, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit

# Required settings must exist before app modules are imported.
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")
os.environ.setdefault("POSTGRES_PASSWORD", "localdev")

import psycopg2
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage
from psycopg2 import sql

from app.config import config
from app.db.connection import close_pool, init_pool
from app.graph.graph import init_graph
from app.main import create_app
from app.services.api_key_service import ApiKeyService

PROJECT_ROOT = Path(__file__).parent.parent
TEST_USAGE = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}

HeaderFactory = Callable[..., dict[str, str]]


def _test_database_url() -> str:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    url = urlsplit(config.database_url)
    name = url.path if url.path.endswith("_test") else f"{url.path}_test"
    return urlunsplit(url._replace(path=name))


def create_database(url: str) -> None:
    """Create the database the URL points to, unless it exists."""
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    conn = psycopg2.connect(urlunsplit(parts._replace(path="/postgres")))
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
            if cur.fetchone() is None:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    finally:
        conn.close()


def alembic_config() -> Config:
    return Config(str(PROJECT_ROOT / "alembic.ini"))


@pytest.fixture(scope="session", autouse=True)
def _app_runtime() -> Iterator[None]:
    """Point the app at a migrated test database and initialize its shared resources."""
    config.database_url_override = _test_database_url()
    create_database(config.database_url)
    command.upgrade(alembic_config(), "head")
    init_pool()
    init_graph()
    yield
    close_pool()


@pytest.fixture(autouse=True)
def _clean_tables() -> None:
    """Start every test with empty tables."""
    conn = psycopg2.connect(config.database_url)
    try:
        with conn, conn.cursor() as cur:
            cur.execute("TRUNCATE api_keys, agent_sessions, agent_messages, documents")
    finally:
        conn.close()


@pytest.fixture(scope="session")
async def client(_app_runtime: None) -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP client wired to the FastAPI app."""
    transport = ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
def auth_header() -> HeaderFactory:
    """Create a key directly in the database and return its Authorization header."""

    def create(role: str = "user", tenant_id: str = "default") -> dict[str, str]:
        plaintext, _ = ApiKeyService().create_key(f"test-{role}", role, tenant_id)
        return {"Authorization": f"Bearer {plaintext}"}

    return create


@pytest.fixture
def admin_key_header(auth_header: HeaderFactory) -> dict[str, str]:
    return auth_header("admin")


@pytest.fixture
def user_key_header(auth_header: HeaderFactory) -> dict[str, str]:
    return auth_header("user")


class FakeLLM:
    """Stands in for ChatOpenAI. Replies from `replies` in order and records its prompts."""

    def __init__(self) -> None:
        self.replies: list[AIMessage | Exception] = []
        self.prompts: list[list[BaseMessage]] = []

    def reply(self, content: str = "Mocked reply.", **kwargs: object) -> None:
        self.replies.append(AIMessage(content=content, usage_metadata=TEST_USAGE, **kwargs))

    def bind_tools(self, _tools: object) -> "FakeLLM":
        return self

    async def ainvoke(self, messages: list[BaseMessage]) -> BaseMessage:
        self.prompts.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        # A real chat model, so LangGraph sees the same streaming callbacks as in production.
        streamed = await GenericFakeChatModel(messages=iter([reply])).ainvoke(messages)
        # It drops tool calls when streaming, so return the scripted reply under the same ID.
        return reply.model_copy(update={"id": streamed.id})


@pytest.fixture
def llm() -> Generator[FakeLLM, None, None]:
    fake = FakeLLM()
    with patch("app.graph.nodes.ChatOpenAI", return_value=fake):
        yield fake


class FakeEmbeddings:
    """Stands in for the OpenAI client. Texts that share words get similar vectors."""

    def __init__(self) -> None:
        self.embeddings = self
        self.texts: list[str] = []  # Everything that was embedded

    def create(self, input: list[str], model: str) -> SimpleNamespace:
        self.texts.extend(input)
        return SimpleNamespace(data=[SimpleNamespace(embedding=self._vector(t)) for t in input])

    @staticmethod
    def _vector(text: str) -> list[float]:
        vector = [0.01] * 256
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vector[zlib.crc32(word.encode()) % 256] += 1.0
        return vector


@pytest.fixture
def embeddings() -> Generator[FakeEmbeddings, None, None]:
    fake = FakeEmbeddings()
    with patch("app.graph.embeddings.OpenAI", return_value=fake):
        yield fake
