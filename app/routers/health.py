# These handlers are plain `def`, so FastAPI runs their blocking database calls in a thread.

import logging

from fastapi import APIRouter, Depends, Response

from app import __version__
from app.db.connection import db_conn
from app.graph.graph import get_graph
from app.middleware.auth import bearer_scheme
from app.models.responses import DetailedHealthResponse, HealthResponse, ReadinessResponse

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


def _database_ok() -> bool:
    try:
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1")
        return True
    except Exception:
        logger.exception("health_check_db_failed")
        return False


def _graph_ok() -> bool:
    try:
        get_graph()
        return True
    except RuntimeError:
        logger.exception("health_check_graph_failed")
        return False


@router.head("/health", include_in_schema=False)  # Some load balancers probe with HEAD
@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Liveness probe. Returns 200 as long as the process is running."""
    return HealthResponse(status="ok", version=__version__)


@router.head("/health/ready", include_in_schema=False)
@router.get("/health/ready", response_model=ReadinessResponse)
def readiness(response: Response) -> ReadinessResponse:
    """Readiness probe. Returns 503 while the app cannot serve requests. No API key needed."""
    if _database_ok() and _graph_ok():
        return ReadinessResponse(status="ok")
    response.status_code = 503
    return ReadinessResponse(status="degraded")


@router.get(
    "/health/detailed",
    response_model=DetailedHealthResponse,
    dependencies=[Depends(bearer_scheme)],
)
def detailed_health(response: Response) -> DetailedHealthResponse:
    """Status of each dependency. Returns 503 if any of them is failing."""
    database, graph = _database_ok(), _graph_ok()
    healthy = database and graph
    if not healthy:
        response.status_code = 503
    return DetailedHealthResponse(
        status="ok" if healthy else "degraded",
        version=__version__,
        database="ok" if database else "error",
        graph="ok" if graph else "error",
        checks={
            "database": "SELECT 1 succeeded" if database else "query failed, see server logs",
            "graph": "compiled and ready" if graph else "not initialized",
        },
    )
