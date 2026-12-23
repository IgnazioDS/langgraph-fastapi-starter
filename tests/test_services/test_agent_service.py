from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from app.config import config
from app.services.agent_service import AgentService


def _service(*replies: BaseMessage) -> tuple[AgentService, AsyncMock]:
    """A service whose graph appends the given replies, one per run."""
    remaining = list(replies)

    async def invoke(state: dict[str, object], _config: object) -> dict[str, object]:
        return {
            **state,
            "messages": [*state["messages"], remaining.pop(0)],  # type: ignore[misc]
            "input_tokens": 5,
            "output_tokens": 10,
        }

    graph = MagicMock()
    graph.ainvoke = AsyncMock(side_effect=invoke)
    return AgentService(graph), graph.ainvoke


async def test_run_returns_response_with_usage() -> None:
    service, _ = _service(AIMessage("Test response"))
    result = await service.run("s1", "default", "Hello")
    assert (result.session_id, result.response) == ("s1", "Test response")
    assert result.run_id.startswith("run_")
    assert (result.usage.input_tokens, result.usage.output_tokens) == (5, 10)


async def test_empty_reply_does_not_repeat_the_previous_answer() -> None:
    service, _ = _service(AIMessage("previous answer"), AIMessage(""))
    await service.run("s1", "default", "one")
    assert (await service.run("s1", "default", "two")).response == ""


async def test_structured_content_is_returned_as_text() -> None:
    blocks = AIMessage(content=[{"type": "text", "text": "a"}, {"type": "text", "text": "b"}])
    service, _ = _service(blocks)
    assert (await service.run("s1", "default", "Hello")).response == "ab"


async def test_history_limit_keeps_the_newest_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "agent_history_limit", 2)
    service, invoke = _service(*(AIMessage(f"a{i}") for i in range(3)))
    for i in range(3):
        await service.run("s1", "default", f"q{i}")

    sent = invoke.call_args.args[0]["messages"]
    assert [(type(m), m.content) for m in sent] == [
        (HumanMessage, "q1"),
        (AIMessage, "a1"),
        (HumanMessage, "q2"),
    ]
    session = await service.get_session("s1", "default")
    assert session is not None
    assert len(session.messages) == 6  # Nothing is deleted


async def test_get_session_returns_none_for_missing() -> None:
    service, _ = _service()
    assert await service.get_session("nonexistent", "default") is None
