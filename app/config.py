# EXTENSION POINT: Add new environment variables here.
# Each field corresponds to an env var (by default, uppercase field name).
# Required fields have no default value — the app will fail to start if they're missing.
# Optional fields have default values shown inline.
#
# Never read os.environ directly in any other file. All config lives here.

from typing import Literal
from urllib.parse import quote

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_POSTGRES_SCHEMES = ("postgresql+psycopg2://", "postgresql://", "postgres://")


class AppConfig(BaseSettings):
    # ─── Database ─────────────────────────────────────────────────────────────
    postgres_host: str = "localhost"         # POSTGRES_HOST
    postgres_port: int = 5432               # POSTGRES_PORT
    postgres_db: str = "agentdb"            # POSTGRES_DB
    postgres_user: str = "agent"            # POSTGRES_USER
    postgres_password: str                   # POSTGRES_PASSWORD — required, no default
    # DATABASE_URL — optional. Overrides every POSTGRES_* value, for the app AND migrations.
    database_url_override: str | None = Field(default=None, validation_alias="DATABASE_URL")
    database_pool_size: int = Field(default=10, ge=1)            # DATABASE_POOL_SIZE
    database_pool_timeout: float = Field(default=10.0, gt=0)     # DATABASE_POOL_TIMEOUT (seconds)

    # ─── LLM ──────────────────────────────────────────────────────────────────
    openai_api_key: str                      # OPENAI_API_KEY — required, no default
    openai_base_url: str | None = None       # OPENAI_BASE_URL — any OpenAI-compatible server
    llm_model: str = "gpt-4o-mini"          # LLM_MODEL
    llm_timeout: float = Field(default=60.0, gt=0)   # LLM_TIMEOUT (seconds, per model call)
    embedding_model: str = "text-embedding-3-small"  # EMBEDDING_MODEL
    tavily_api_key: str | None = None        # TAVILY_API_KEY — optional

    # ─── Agent limits ─────────────────────────────────────────────────────────
    # Graph steps allowed per run. Caps the spend of a model stuck calling tools.
    agent_recursion_limit: int = Field(default=25, ge=1)         # AGENT_RECURSION_LIMIT
    # Most recent messages sent to the model. Older ones stay in the database.
    agent_history_limit: int = Field(default=50, ge=1)           # AGENT_HISTORY_LIMIT

    # ─── Auth ─────────────────────────────────────────────────────────────────
    # Admin keys in this tenant manage keys for every tenant.
    # Admin keys in any other tenant only manage their own tenant's keys.
    operator_tenant_id: str = "default"      # OPERATOR_TENANT_ID

    # ─── App ──────────────────────────────────────────────────────────────────
    app_env: Literal["development", "production"] = "development"  # APP_ENV
    log_level: str = "INFO"                  # LOG_LEVEL
    log_format: Literal["json", "text"] = "json"  # LOG_FORMAT

    @property
    def database_url(self) -> str:
        """Connection URL in the plain form libpq and psycopg2 accept."""
        if self.database_url_override:
            for scheme in _POSTGRES_SCHEMES:
                if self.database_url_override.startswith(scheme):
                    return "postgresql://" + self.database_url_override[len(scheme):]
            raise ValueError("DATABASE_URL must start with postgresql://")
        user = quote(self.postgres_user, safe="")
        password = quote(self.postgres_password, safe="")
        database = quote(self.postgres_db, safe="")
        return f"postgresql://{user}:{password}@{self.postgres_host}:{self.postgres_port}/{database}"

    @property
    def sqlalchemy_url(self) -> str:
        """Same database, with the driver named explicitly.

        SQLAlchemy 2.1 changed what a bare postgresql:// URL loads, so never rely on
        the default. Used by Alembic only.
        """
        return self.database_url.replace("postgresql://", "postgresql+psycopg2://", 1)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    model_config = SettingsConfigDict(
        env_file=".env", case_sensitive=False, extra="ignore", env_ignore_empty=True
    )


# Singleton — imported by everything else. Never instantiated twice.
config = AppConfig()  # type: ignore[call-arg]
