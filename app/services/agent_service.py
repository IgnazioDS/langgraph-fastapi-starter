import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import cast

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph

from app.config import config
from app.db.connection import db_conn
from app.db.queries import (
    GET_RECENT_SESSION_MESSAGES,
    GET_SESSION,
    GET_SESSION_MESSAGES,
    INSERT_MESSAGE,
    RECORD_SESSION_TURN,
)
from app.graph.state import AgentState
from app.graph.tracing import StepLogger
from app.models.responses import MessageResponse, RunAgentResponse, SessionResponse, TokenUsage


def _new_run_id() -> str:
    timestamp = datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%S%f")
    return f"run_{timestamp}_{uuid.uuid4().hex[:8]}"


def _final_text(messages: list[BaseMessage]) -> str:
    """Text of the reply that ended the run.

    Only the last message counts. Searching further back could return the answer to an
    earlier turn, because the state also contains the conversation history.
    """
    if messages and isinstance(messages[-1], AIMessage):
        return str(messages[-1].text)
    return ""


def _run_config(state: AgentState) -> RunnableConfig:
    return {
        "recursion_limit": config.agent_recursion_limit,
        "callbacks": [StepLogger(state["run_id"], state["tenant_id"])],
        # Shown in LangSmith when tracing is enabled
        "metadata": {"agent_run_id": state["run_id"], "session_id": state["session_id"]},
    }


class AgentService:
    """Runs one conversational turn: load history → run the graph → save both messages.

    Nothing is saved if the graph fails or a streaming client disconnects, so a session
    never contains a question without its answer.
    """

    def __init__(
        self,
        graph: CompiledStateGraph[AgentState, None, AgentState, AgentState],
    ) -> None:
        self._graph = graph

    async def run(self, session_id: str, tenant_id: str, message: str) -> RunAgentResponse:
        """Run the agent for a single turn and return the complete response."""
        state = await self._initial_state(session_id, tenant_id, message)
        result = cast(AgentState, await self._graph.ainvoke(state, _run_config(state)))
        return await self._finish(result, state, message)

    async def stream(
        self, session_id: str, tenant_id: str, message: str
    ) -> AsyncIterator[str | RunAgentResponse]:
        """Run the agent for a single turn, yielding text as the model produces it.

        Yields str chunks, then exactly one RunAgentResponse once the turn is saved.
        """
        state = await self._initial_state(session_id, tenant_id, message)
        result = state
        async for mode, chunk in self._graph.astream(
            state, _run_config(state), stream_mode=["messages", "values"]
        ):
            if mode == "values":
                result = cast(AgentState, chunk)
                continue
            token, _metadata = cast(tuple[BaseMessage, dict[str, object]], chunk)
            if isinstance(token, AIMessage) and token.text:
                yield str(token.text)
        yield await self._finish(result, state, message)

    async def get_session(
        self, session_id: str, tenant_id: str, limit: int = 100, before: int | None = None
    ) -> SessionResponse | None:
        """Load a session and one page of its messages. Returns None if not found."""
        return await asyncio.to_thread(self._load_session, session_id, tenant_id, limit, before)

    async def _initial_state(self, session_id: str, tenant_id: str, message: str) -> AgentState:
        history = await asyncio.to_thread(self._load_history, session_id, tenant_id)
        return {
            "messages": [*history, HumanMessage(content=message)],
            "session_id": session_id,
            "tenant_id": tenant_id,
            "context": [],
            "run_id": _new_run_id(),
            "input_tokens": 0,
            "output_tokens": 0,
        }

    async def _finish(
        self, result: AgentState, initial: AgentState, message: str
    ) -> RunAgentResponse:
        response = RunAgentResponse(
            session_id=initial["session_id"],
            response=_final_text(result["messages"]),
            run_id=initial["run_id"],
            usage=TokenUsage(
                input_tokens=result.get("input_tokens", 0),
                output_tokens=result.get("output_tokens", 0),
            ),
        )
        await asyncio.to_thread(self._save_turn, initial["tenant_id"], message, response)
        return response

    # ─── Database access: synchronous, always called through asyncio.to_thread ────

    def _load_history(self, session_id: str, tenant_id: str) -> list[BaseMessage]:
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute(
                GET_RECENT_SESSION_MESSAGES,
                {
                    "session_id": session_id,
                    "tenant_id": tenant_id,
                    "limit": config.agent_history_limit,
                },
            )
            rows = cur.fetchall()

        return [
            HumanMessage(content=content) if role == "user" else AIMessage(content=content)
            for role, content in reversed(rows)
        ]

    def _save_turn(self, tenant_id: str, message: str, response: RunAgentResponse) -> None:
        turn: list[tuple[str, str, dict[str, str]]] = [
            ("user", message, {}),
            ("assistant", response.response, {"run_id": response.run_id}),
        ]
        session = {"session_id": response.session_id, "tenant_id": tenant_id}
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute(
                RECORD_SESSION_TURN,
                {"id": str(uuid.uuid4()), "new_messages": len(turn), **session},
            )
            for role, content, metadata in turn:
                cur.execute(
                    INSERT_MESSAGE,
                    {
                        "id": str(uuid.uuid4()),
                        "role": role,
                        "content": content,
                        "metadata": json.dumps(metadata),
                        **session,
                    },
                )

    def _load_session(
        self, session_id: str, tenant_id: str, limit: int, before: int | None
    ) -> SessionResponse | None:
        params = {"session_id": session_id, "tenant_id": tenant_id}
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute(GET_SESSION, params)
            row = cur.fetchone()
            if row is None:
                return None
            # One extra row tells whether an older page exists
            cur.execute(GET_SESSION_MESSAGES, {**params, "limit": limit + 1, "before": before})
            message_rows = cur.fetchall()

        message_count, created_at, last_active_at = row
        page = message_rows[:limit]
        return SessionResponse(
            session_id=session_id,
            message_count=message_count,
            created_at=created_at,
            last_active_at=last_active_at,
            messages=[
                MessageResponse(role=role, content=content, created_at=sent_at)
                for _seq, role, content, sent_at in reversed(page)
            ],
            next_before=page[-1][0] if len(message_rows) > limit else None,
        )
