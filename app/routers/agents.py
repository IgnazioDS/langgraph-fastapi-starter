# EXTENSION POINT: Add new agent endpoints here.
# Follow the pattern: validate input → call service → handle errors → return typed response.
# Add new request/response models to app/models/ before adding endpoints.
#
# To support multiple graphs, pass a graph_name param and select in AgentService.

import logging
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel

from app.graph.graph import get_graph
from app.middleware.auth import bearer_scheme
from app.models.requests import NO_NUL, RunAgentRequest
from app.models.responses import ErrorResponse, RunAgentResponse, SessionResponse, StreamToken
from app.services.agent_service import AgentService

router = APIRouter(tags=["agents"], dependencies=[Depends(bearer_scheme)])
logger = logging.getLogger(__name__)


def get_agent_service() -> AgentService:
    """FastAPI dependency that returns an AgentService bound to the compiled graph."""
    return AgentService(get_graph())


def _agent_error(error: Exception, request_id: str | None) -> ErrorResponse:
    """Log a failed run and describe it without exposing internal details."""
    logger.error("agent_run_failed", exc_info=error, extra={"request_id": request_id})
    if isinstance(error, GraphRecursionError):
        return ErrorResponse(
            code="AGENT_STEP_LIMIT",
            message="The agent did not finish within its step limit.",
            request_id=request_id,
        )
    return ErrorResponse(
        code="AGENT_ERROR", message="Agent execution failed.", request_id=request_id
    )


def _sse(event: str, data: BaseModel) -> str:
    # model_dump_json never emits raw newlines, so one data: line is always enough.
    return f"event: {event}\ndata: {data.model_dump_json()}\n\n"


async def _stream_events(
    events: AsyncIterator[str | RunAgentResponse], request_id: str | None
) -> AsyncIterator[str]:
    """Encode a run as SSE: any number of `token` events, then one `done` or `error`."""
    try:
        async for event in events:
            if isinstance(event, str):
                yield _sse("token", StreamToken(text=event))
            else:
                yield _sse("done", event)
    except Exception as e:
        # The 200 status is already sent, so the failure has to travel in the stream.
        yield _sse("error", _agent_error(e, request_id))


@router.post(
    "/v1/agent/run",
    response_model=RunAgentResponse,
    responses={
        200: {
            "description": "JSON, or Server-Sent Events when `stream` is true",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def run_agent(
    request: RunAgentRequest,
    http_request: Request,
    agent_service: Annotated[AgentService, Depends(get_agent_service)],
) -> RunAgentResponse | StreamingResponse:
    """Run the agent for a single conversational turn.

    The session_id groups messages into a conversation. Use the same session_id
    across calls to maintain context. Conversations are tenant-isolated.

    With `stream: true` the response is a stream of Server-Sent Events: `token` events
    carrying `{"text": ...}`, then a final `done` event with the same body as the JSON
    response, or an `error` event. Text the model writes before calling a tool is streamed
    too, so treat the `response` in `done` as the final answer.
    """
    tenant_id: str = http_request.state.tenant_id
    request_id: str | None = getattr(http_request.state, "request_id", None)

    if request.stream:
        events = agent_service.stream(request.session_id, tenant_id, request.message)
        return StreamingResponse(
            _stream_events(events, request_id),
            media_type="text/event-stream",
            # X-Accel-Buffering stops nginx from holding tokens back.
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    try:
        return await agent_service.run(request.session_id, tenant_id, request.message)
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=_agent_error(e, request_id).model_dump()
        ) from e


@router.get("/v1/agent/sessions/{session_id}", response_model=SessionResponse)
async def get_session(
    session_id: Annotated[str, Path(max_length=255, pattern=NO_NUL)],
    http_request: Request,
    agent_service: Annotated[AgentService, Depends(get_agent_service)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
) -> SessionResponse:
    """Retrieve a session's most recent messages, oldest first.

    For older messages, repeat the request with `before` set to `next_before`.
    """
    tenant_id: str = http_request.state.tenant_id
    request_id: str | None = getattr(http_request.state, "request_id", None)
    try:
        session = await agent_service.get_session(session_id, tenant_id, limit, before)
    except Exception as e:
        logger.exception("get_session_failed", extra={"request_id": request_id})
        raise HTTPException(
            status_code=500,
            detail=ErrorResponse(
                code="SESSION_ERROR",
                message="Failed to retrieve session.",
                request_id=request_id,
            ).model_dump(),
        ) from e
    if session is None:
        raise HTTPException(
            status_code=404,
            detail=ErrorResponse(
                code="SESSION_NOT_FOUND",
                message=f"Session {session_id} not found.",
                request_id=request_id,
            ).model_dump(),
        )
    return session
