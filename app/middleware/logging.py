import json
import logging
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.config import config

# Set for the duration of a request, so every log line written while handling it can be
# found by request_id, including lines from the graph and its tools.
_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# Attributes every LogRecord has. Anything else was passed through extra={...}.
_STANDARD_ATTRIBUTES = frozenset(
    {*logging.makeLogRecord({}).__dict__, "message", "asctime", "taskName"}
)


def _setup_logging() -> None:
    """Configure the root logger with JSON or text formatter based on LOG_FORMAT."""
    root = logging.getLogger()
    root.setLevel(config.log_level.upper())

    if root.handlers:
        return  # Already configured

    handler = logging.StreamHandler()
    handler.setFormatter(_JsonFormatter() if config.log_format == "json" else _TextFormatter())
    root.addHandler(handler)


def _extra_fields(record: logging.LogRecord) -> dict[str, object]:
    """Fields passed via logger.info("event", extra={...}), plus the current request_id."""
    extras = {k: v for k, v in record.__dict__.items() if k not in _STANDARD_ATTRIBUTES}
    request_id = _request_id.get()
    return {"request_id": request_id, **extras} if request_id else extras


class _JsonFormatter(logging.Formatter):
    """Outputs each log record as a single JSON line, with extra fields at the top level."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            **_extra_fields(record),
        }
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class _TextFormatter(logging.Formatter):
    """Human-readable lines for development, with extra fields as key=value."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")

    def formatMessage(self, record: logging.LogRecord) -> str:  # noqa: N802
        fields = " ".join(f"{k}={v}" for k, v in _extra_fields(record).items())
        line = super().formatMessage(record)
        return f"{line} {fields}" if fields else line


class LoggingMiddleware(BaseHTTPMiddleware):
    """Injects a request_id, attaches it to request.state, and logs each request."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request_id = uuid.uuid4().hex[:16]
        request.state.request_id = request_id
        _request_id.set(request_id)

        start = time.monotonic()
        status_code = 500  # Reported if the handler raises
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            # For streamed responses this is the time to the first byte.
            logging.getLogger("app.access").info(
                "http_request",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "duration_ms": int((time.monotonic() - start) * 1000),
                    "tenant_id": getattr(request.state, "tenant_id", None),
                },
            )
