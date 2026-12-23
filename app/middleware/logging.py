import json
import logging
import time
import uuid
from datetime import UTC, datetime

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.config import config


def _setup_logging() -> None:
    """Configure the root logger with JSON or text formatter based on LOG_FORMAT."""
    root = logging.getLogger()
    root.setLevel(config.log_level.upper())

    if root.handlers:
        return  # Already configured

    handler = logging.StreamHandler()

    if config.log_format == "json":
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s %(levelname)s [%(name)s] %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )

    root.addHandler(handler)


class _JsonFormatter(logging.Formatter):
    """Outputs each log record as a single JSON line.

    Merges any extra= dict fields directly into the top-level JSON object.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }

        # Merge extra fields (passed via logger.info("event", extra={...}))
        for key, value in record.__dict__.items():
            if key not in (
                "name", "msg", "args", "levelname", "levelno", "pathname",
                "filename", "module", "exc_info", "exc_text", "stack_info",
                "lineno", "funcName", "created", "msecs", "relativeCreated",
                "thread", "threadName", "processName", "process", "message",
                "taskName",
            ):
                payload[key] = value

        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


class LoggingMiddleware(BaseHTTPMiddleware):
    """Injects a request_id, attaches it to request.state, and logs each request."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request_id = uuid.uuid4().hex[:16]
        request.state.request_id = request_id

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
