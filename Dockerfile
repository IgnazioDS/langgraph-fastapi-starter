FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# Exactly the versions in uv.lock, without the project itself, so this layer is cached
# until a dependency changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --extra prod

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PATH="/app/.venv/bin:$PATH" \
    WEB_CONCURRENCY=4
RUN useradd --system --uid 10001 --no-create-home app
COPY --from=builder /app/.venv .venv
COPY . .
USER app

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD ["python", "scripts/health_check.py"]

EXPOSE 8000
# Gunicorn reads the worker count from WEB_CONCURRENCY.
CMD ["gunicorn", "app.main:app", \
     "--no-control-socket", \
     "--worker-class", "uvicorn.workers.UvicornWorker", \
     "--bind", "0.0.0.0:8000", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]
