import json

from httpx import AsyncClient
from langchain_core.messages import AIMessage

from tests.conftest import FakeLLM, HeaderFactory

RUN = "/v1/agent/run"


def _parse_sse(body: str) -> list[tuple[str, dict[str, object]]]:
    events = []
    for block in body.strip().split("\n\n"):
        event, data = block.split("\n")
        events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


async def test_run_agent_returns_response(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM
) -> None:
    llm.reply("Hi there.")
    response = await client.post(
        RUN, json={"session_id": "s1", "message": "Hello"}, headers=user_key_header
    )
    assert response.status_code == 200
    body = response.json()
    assert body.pop("run_id").startswith("run_")
    assert body == {
        "session_id": "s1",
        "response": "Hi there.",
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


async def test_history_is_ordered_and_sent_to_the_model(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM
) -> None:
    for i in range(3):
        llm.reply(f"answer {i}")
        await client.post(
            RUN, json={"session_id": "s1", "message": f"question {i}"}, headers=user_key_header
        )

    expected = ["question 0", "answer 0", "question 1", "answer 1", "question 2", "answer 2"]
    assert [m.content for m in llm.prompts[-1]] == expected[:-1]

    body = (await client.get("/v1/agent/sessions/s1", headers=user_key_header)).json()
    assert [m["content"] for m in body["messages"]] == expected
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"] * 3
    assert body["message_count"] == 6


async def test_tenants_sharing_a_session_id_are_isolated(
    client: AsyncClient, auth_header: HeaderFactory, llm: FakeLLM
) -> None:
    """session_id comes from the client, so two tenants can pick the same one."""
    acme, globex = auth_header(tenant_id="acme"), auth_header(tenant_id="globex")
    llm.reply("noted")
    await client.post(RUN, json={"session_id": "shared", "message": "SECRET"}, headers=acme)

    # Unknown to the other tenant until it creates its own session
    assert (await client.get("/v1/agent/sessions/shared", headers=globex)).status_code == 404

    llm.reply("hello")
    await client.post(RUN, json={"session_id": "shared", "message": "hi"}, headers=globex)

    assert [m.content for m in llm.prompts[-1]] == ["hi"]
    body = (await client.get("/v1/agent/sessions/shared", headers=globex)).json()
    assert [m["content"] for m in body["messages"]] == ["hi", "hello"]
    assert body["message_count"] == 2
    body = (await client.get("/v1/agent/sessions/shared", headers=acme)).json()
    assert [m["content"] for m in body["messages"]] == ["SECRET", "noted"]
    assert body["message_count"] == 2


async def test_streaming_sends_tokens_then_done_and_saves_the_turn(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM
) -> None:
    llm.reply("Streaming works well.")
    response = await client.post(
        RUN, json={"session_id": "s1", "message": "Hi", "stream": True}, headers=user_key_header
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = _parse_sse(response.text)
    tokens = [data["text"] for name, data in events if name == "token"]
    assert len(tokens) > 1
    assert "".join(map(str, tokens)) == "Streaming works well."
    assert [name for name, _ in events] == ["token"] * len(tokens) + ["done"]
    assert events[-1][1]["response"] == "Streaming works well."
    assert events[-1][1]["session_id"] == "s1"

    body = (await client.get("/v1/agent/sessions/s1", headers=user_key_header)).json()
    assert [m["content"] for m in body["messages"]] == ["Hi", "Streaming works well."]


async def test_streaming_does_not_replay_history(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM
) -> None:
    llm.reply("first")
    await client.post(RUN, json={"session_id": "s1", "message": "1"}, headers=user_key_header)
    llm.reply("second")
    response = await client.post(
        RUN, json={"session_id": "s1", "message": "2", "stream": True}, headers=user_key_header
    )
    tokens = [data["text"] for name, data in _parse_sse(response.text) if name == "token"]
    assert "".join(map(str, tokens)) == "second"


async def test_streaming_includes_text_written_before_a_tool_call(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM
) -> None:
    call = {"name": "web_search", "args": {"query": "x"}, "id": "c1", "type": "tool_call"}
    llm.reply("Let me search. ", tool_calls=[call])
    llm.reply("It is 42.")
    response = await client.post(
        RUN, json={"session_id": "s1", "message": "Hi", "stream": True}, headers=user_key_header
    )
    events = _parse_sse(response.text)
    tokens = [str(data["text"]) for name, data in events if name == "token"]
    assert "".join(tokens) == "Let me search. It is 42."  # The tool's own output is not sent
    assert events[-1][1]["response"] == "It is 42."


async def test_session_history_is_paginated(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM
) -> None:
    for i in range(2):
        llm.reply(f"a{i}")
        await client.post(
            RUN, json={"session_id": "s1", "message": f"q{i}"}, headers=user_key_header
        )
    path, pages, before = "/v1/agent/sessions/s1?limit=3", [], ""
    while True:
        body = (await client.get(path + before, headers=user_key_header)).json()
        assert body["message_count"] == 4
        pages.append([m["content"] for m in body["messages"]])
        if body["next_before"] is None:
            break
        before = f"&before={body['next_before']}"
    assert pages == [["a0", "q1", "a1"], ["q0"]]
    too_many = await client.get("/v1/agent/sessions/s1?limit=501", headers=user_key_header)
    assert too_many.status_code == 422


async def test_streaming_failure_sends_error_event_and_saves_nothing(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM
) -> None:
    llm.replies.append(RuntimeError("secret internal detail"))
    response = await client.post(
        RUN, json={"session_id": "s1", "message": "Hi", "stream": True}, headers=user_key_header
    )
    [(name, data)] = _parse_sse(response.text)
    assert (name, data["code"]) == ("error", "AGENT_ERROR")
    assert data["request_id"] == response.headers["X-Request-ID"]
    assert "secret" not in response.text
    session = await client.get("/v1/agent/sessions/s1", headers=user_key_header)
    assert session.status_code == 404


async def test_failure_returns_error_envelope(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM
) -> None:
    llm.replies.append(RuntimeError("secret internal detail"))
    response = await client.post(
        RUN, json={"session_id": "s1", "message": "Hi"}, headers=user_key_header
    )
    assert response.status_code == 500
    assert response.json()["code"] == "AGENT_ERROR"
    assert "secret" not in response.text


async def test_endless_tool_loop_stops_at_step_limit(
    client: AsyncClient, user_key_header: dict[str, str], llm: FakeLLM
) -> None:
    call = {"name": "web_search", "args": {"query": "x"}, "type": "tool_call"}
    llm.replies = [AIMessage("", tool_calls=[{**call, "id": f"c{i}"}]) for i in range(100)]
    response = await client.post(
        RUN, json={"session_id": "s1", "message": "loop"}, headers=user_key_header
    )
    assert response.status_code == 500
    assert response.json()["code"] == "AGENT_STEP_LIMIT"
    assert len(llm.prompts) <= 13


async def test_missing_session_returns_404(
    client: AsyncClient, user_key_header: dict[str, str]
) -> None:
    response = await client.get("/v1/agent/sessions/nonexistent", headers=user_key_header)
    assert response.status_code == 404
    assert response.json()["code"] == "SESSION_NOT_FOUND"


async def test_nul_characters_are_rejected(
    client: AsyncClient, user_key_header: dict[str, str]
) -> None:
    """PostgreSQL cannot store NUL, so it must fail validation and not the query."""
    response = await client.post(
        RUN, json={"session_id": "s1", "message": "a\x00b"}, headers=user_key_header
    )
    assert response.status_code == 422
    assert response.json()["details"][0]["field"] == "body.message"
    response = await client.get("/v1/agent/sessions/a%00b", headers=user_key_header)
    assert response.status_code == 422


async def test_run_agent_requires_auth(client: AsyncClient) -> None:
    response = await client.post(RUN, json={"session_id": "s1", "message": "Hello"})
    assert response.status_code == 401
    assert response.json()["code"] == "MISSING_API_KEY"
