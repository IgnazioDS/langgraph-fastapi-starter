import json
import logging
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from app.middleware.logging import _JsonFormatter
from tests.conftest import FakeEmbeddings, FakeLLM


class _Capture(logging.Handler):
    """Formats while the request is running, as the real handler does."""

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(_JsonFormatter())
        self.lines: list[dict[str, object]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(json.loads(self.format(record)))


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Capture]:
    capture = _Capture()
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [capture])
    previous = root.level
    root.setLevel(logging.INFO)
    yield capture
    root.setLevel(previous)


@pytest.mark.parametrize("stream", [False, True])
async def test_every_step_is_logged_with_the_request_id_and_no_content(
    client: AsyncClient,
    user_key_header: dict[str, str],
    llm: FakeLLM,
    embeddings: FakeEmbeddings,
    steps: _Capture,
    stream: bool,
) -> None:
    call = {"name": "web_search", "args": {"query": "SECRET"}, "id": "c1", "type": "tool_call"}
    llm.reply("SECRET", tool_calls=[call])
    llm.reply("SECRET")
    response = await client.post(
        "/v1/agent/run",
        json={"session_id": "s1", "message": "SECRET", "stream": stream},
        headers=user_key_header,
    )

    logged = [line for line in steps.lines if line["event"] == "agent_step"]
    assert [s["step"] for s in logged] == ["retrieve", "model", "tool:web_search", "model"]
    assert {s["status"] for s in logged} == {"ok"}
    assert {s["request_id"] for s in logged} == {response.headers["X-Request-ID"]}
    assert len({s["run_id"] for s in logged}) == 1
    assert all(isinstance(s["duration_ms"], int) for s in logged)
    assert "SECRET" not in json.dumps(steps.lines)


async def test_failed_retrieval_and_tools_are_logged_as_errors_and_the_run_continues(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM, steps: _Capture
) -> None:
    call = {"name": "retrieve_documents", "args": {"query": "q"}, "id": "c1", "type": "tool_call"}
    llm.reply("", tool_calls=[call])
    llm.reply("done")
    with (
        patch("app.graph.tools.db_conn", side_effect=RuntimeError("broken")),
        patch("app.graph.nodes.search_documents", side_effect=RuntimeError("broken")),
    ):
        response = await client.post(
            "/v1/agent/run", json={"session_id": "s1", "message": "q"}, headers=user_key_header
        )

    assert response.json()["response"] == "done"
    logged = [(s["step"], s["status"]) for s in steps.lines if s["event"] == "agent_step"]
    assert logged == [
        ("retrieve", "error"),
        ("model", "ok"),
        ("tool:retrieve_documents", "error"),
        ("model", "ok"),
    ]
    assert "Document retrieval failed" in str(llm.prompts[1][-1].content)
