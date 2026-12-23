# EXTENSION POINT: Send agent steps to your own observability stack here.
# Every model and tool call of a run passes through StepLogger. For hosted traces without
# code, set the LANGSMITH_* environment variables instead (see the README).

import logging
import time
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, LLMResult

logger = logging.getLogger("app.agent")


class StepLogger(BaseCallbackHandler):
    """Logs one `agent_step` line per model or tool call: what ran, how long, how many tokens.

    Never logs prompts, answers, or tool input, because they can hold personal data.
    """

    run_inline = True  # Keeps steps in order. Safe because these methods do not block.

    def __init__(self, run_id: str, tenant_id: str) -> None:
        self._context = {"run_id": run_id, "tenant_id": tenant_id}
        self._started: dict[UUID, tuple[str, float]] = {}

    def _start(self, call_id: UUID, step: str) -> None:
        self._started[call_id] = (step, time.monotonic())

    def _finish(self, call_id: UUID, status: str, **fields: object) -> None:
        step, started = self._started.pop(call_id, ("unknown", time.monotonic()))
        duration_ms = int((time.monotonic() - started) * 1000)
        logger.info(
            "agent_step",
            extra={
                **self._context,
                "step": step,
                "status": status,
                "duration_ms": duration_ms,
                **fields,
            },
        )

    def on_chat_model_start(
        self,
        serialized: dict[str, object],
        messages: list[list[BaseMessage]],
        *,
        run_id: UUID,
        **kwargs: object,
    ) -> None:
        self._start(run_id, "model")

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: object) -> None:
        generation = response.generations[0][0] if response.generations else None
        message = generation.message if isinstance(generation, ChatGeneration) else None
        usage = message.usage_metadata if isinstance(message, AIMessage) else None
        self._finish(
            run_id,
            "ok",
            input_tokens=usage["input_tokens"] if usage else 0,
            output_tokens=usage["output_tokens"] if usage else 0,
        )

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: object) -> None:
        self._finish(run_id, "error", error=type(error).__name__)

    def on_tool_start(
        self, serialized: dict[str, object], input_str: str, *, run_id: UUID, **kwargs: object
    ) -> None:
        self._start(run_id, f"tool:{serialized.get('name', 'unknown')}")

    def on_tool_end(self, output: object, *, run_id: UUID, **kwargs: object) -> None:
        # A handled ToolException arrives here, as a message marked as an error
        failed = isinstance(output, ToolMessage) and output.status == "error"
        self._finish(run_id, "error" if failed else "ok")

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: object) -> None:
        self._finish(run_id, "error", error=type(error).__name__)
