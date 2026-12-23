# EXTENSION POINT: Add your agent's steps here as node functions.
# A node function takes AgentState and returns a dict of state updates.
# Register your node in graph.py with builder.add_node("name", function).
#
# Example:
# def validate_input(state: AgentState) -> dict:
#     """Validate user input before passing to the model."""
#     ...

import logging
from typing import Literal

from langchain_core.messages import BaseMessage, SystemMessage
from langchain_openai import ChatOpenAI

from app.config import config
from app.graph.state import AgentState
from app.graph.tools import TOOLS, search_documents

logger = logging.getLogger(__name__)


def retrieve_context(state: AgentState) -> dict[str, list[str]]:
    """Look up documents for the latest user message, before the first model call.

    Best effort: if retrieval fails, the agent still answers, just without context.
    """
    messages = state["messages"]
    query = str(messages[-1].text).strip() if messages else ""
    if not query:
        return {"context": []}

    try:
        return {"context": search_documents(query, state["tenant_id"])}
    except Exception:
        logger.exception("retrieve_context_failed", extra={"run_id": state["run_id"]})
        return {"context": []}


async def call_model(state: AgentState) -> dict[str, list[BaseMessage] | int]:
    """Invoke the LLM with the current message history and any retrieved context.

    Binds all tools to the model so it can emit tool calls.
    Tracks token usage for the response.
    """
    llm = ChatOpenAI(
        model=config.llm_model,
        api_key=config.openai_api_key,  # type: ignore[arg-type]
        base_url=config.openai_base_url,
        timeout=config.llm_timeout,
        stream_usage=True,  # Report token usage for streamed responses too
    ).bind_tools(TOOLS)

    messages = list(state["messages"])

    # Prepend retrieved context as a system message if available
    context = state.get("context", [])
    if context:
        context_text = "\n\n".join(context)
        system_msg = SystemMessage(
            content=(
                "Use the following retrieved context to help answer the user's question:\n\n"
                f"{context_text}"
            )
        )
        messages = [system_msg, *messages]

    response = await llm.ainvoke(messages)

    usage = response.usage_metadata
    return {
        "messages": [response],
        "input_tokens": state["input_tokens"] + (usage["input_tokens"] if usage else 0),
        "output_tokens": state["output_tokens"] + (usage["output_tokens"] if usage else 0),
    }


def should_continue(state: AgentState) -> Literal["tools", "end"]:
    """Routing function: continue to tools if the model emitted a tool call, else end."""
    messages = state["messages"]
    if not messages:
        return "end"

    last_message = messages[-1]
    tool_calls = getattr(last_message, "tool_calls", None)
    if tool_calls:
        return "tools"
    return "end"
