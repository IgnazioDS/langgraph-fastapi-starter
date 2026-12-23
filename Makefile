.PHONY: up up-all down dev install migrate ingest eval create-key revoke-key test test-verbose lint typecheck check clean format help

APP_NAME = langgraph-fastapi-starter
# Use the project's virtual environment when there is one, otherwise whatever is on PATH.
BIN := $(if $(wildcard .venv/bin/python),.venv/bin/,)
PYTHON := $(BIN)python3

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-18s\033[0m %s\n", $$1, $$2}'

up: ## Start postgres via Docker Compose
	@echo "→ Starting database..."
	docker compose up -d --wait postgres

up-all: ## Build and run everything in Docker: postgres, migrations, API
	@echo "→ Starting the full stack on http://localhost:8000"
	docker compose --profile app up -d --build --wait postgres api

down: ## Stop and remove containers
	@echo "→ Stopping containers..."
	docker compose --profile app down

install: ## Install the locked dependencies into .venv (uses uv if available, else pip)
	@echo "→ Installing dependencies..."
	@if command -v uv >/dev/null; then \
		uv sync --locked --extra dev; \
	else \
		echo "  uv not found: using pip, which ignores uv.lock (https://docs.astral.sh/uv/)"; \
		python3 -m venv .venv && .venv/bin/python -m pip install -q -e ".[dev]"; \
	fi

migrate: ## Run database migrations
	@echo "→ Running migrations..."
	$(BIN)alembic upgrade head

ingest: ## Load .md and .txt files for the agent. Usage: make ingest DOCS=path TENANT=default ROOT=. PRUNE=1
	@echo "→ Ingesting documents..."
	$(PYTHON) scripts/ingest_documents.py --path "$(or $(DOCS),examples/documents)" \
		--tenant-id "$(or $(TENANT),default)" --root "$(or $(ROOT),.)" $(if $(filter 1,$(PRUNE)),--prune)

eval: ## Score the agent's answers with your real model (costs a few cents at most)
	@echo "→ Evaluating answers..."
	$(PYTHON) scripts/run_evals.py

create-key: ## Create an API key. Usage: make create-key NAME="my-key" ROLE="admin"
	@echo "→ Creating API key..."
	$(PYTHON) scripts/create_api_key.py --name "$(or $(NAME),local-dev)" --role "$(or $(ROLE),user)"

revoke-key: ## Revoke an API key by ID. Usage: make revoke-key ID="uuid-here"
	$(if $(ID),,$(error Usage: make revoke-key ID="uuid-here"))
	@echo "→ Revoking key $(ID)..."
	$(PYTHON) scripts/revoke_api_key.py --id "$(ID)" --yes

dev: ## Run development server with auto-reload
	@echo "→ Starting dev server on http://localhost:8000"
	$(BIN)uvicorn app.main:app --reload --host 0.0.0.0 --port 8000 --log-level warning

test: ## Run test suite with coverage (needs `make up`; uses its own database)
	@echo "→ Running tests..."
	$(BIN)pytest -q --tb=short --cov

test-verbose: ## Run tests with verbose output
	$(BIN)pytest -v --tb=long

lint: ## Run ruff linter
	$(BIN)ruff check app/ tests/ scripts/

typecheck: ## Run mypy type checker
	$(BIN)mypy app/

check: lint typecheck test ## Run every check CI runs

clean: ## Remove Python cache files and test artifacts
	find . -path ./.venv -prune -o -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	rm -rf .mypy_cache .pytest_cache .ruff_cache

format: ## Auto-fix linting issues
	$(BIN)ruff check --fix app/ tests/ scripts/
	$(BIN)ruff format app/ tests/ scripts/
