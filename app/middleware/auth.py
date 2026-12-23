# EXTENSION POINT: Replace or extend API key validation here.
# To add OAuth or JWT: verify the token in AuthMiddleware.dispatch() where validate_key() is
# called, and return a ValidatedKey. Everything downstream only reads request.state.

import asyncio
import logging
from typing import Annotated

import psycopg2
from fastapi import Depends, HTTPException, Request, Response
from fastapi.security import HTTPBearer
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse

from app.config import config
from app.db.connection import PoolTimeoutError
from app.models.responses import ErrorResponse
from app.services.api_key_service import ValidatedKey, api_key_service

logger = logging.getLogger(__name__)

# Routes that bypass authentication entirely. Anything not listed here needs a key.
_PUBLIC_ROUTES: set[tuple[str, str]] = {
    ("GET", "/health"),
    ("HEAD", "/health"),
    ("GET", "/health/ready"),
    ("HEAD", "/health/ready"),
    ("GET", "/docs"),
    ("GET", "/openapi.json"),
    ("GET", "/redoc"),
}

# Documentation only: adds the "Authorize" button to /docs. AuthMiddleware does the checking.
bearer_scheme = HTTPBearer(auto_error=False, description="API key from `make create-key`")


def _route_path(request: Request) -> str:
    """Request path without the prefix added by `uvicorn --root-path`."""
    root_path = request.scope.get("root_path", "").rstrip("/")
    return request.url.path.removeprefix(root_path) if root_path else request.url.path


def _error(request: Request, status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=ErrorResponse(
            code=code,
            message=message,
            request_id=getattr(request.state, "request_id", None),
        ).model_dump(),
        headers={"WWW-Authenticate": "Bearer"} if status_code == 401 else None,
    )


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        if (request.method, _route_path(request)) in _PUBLIC_ROUTES:
            return await call_next(request)

        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token:
            return _error(
                request,
                401,
                "MISSING_API_KEY",
                "Authorization header with Bearer token is required.",
            )

        try:
            validated = await asyncio.to_thread(api_key_service.validate_key, token)
        except (psycopg2.OperationalError, PoolTimeoutError):
            logger.exception("auth_database_unavailable")
            return _error(
                request, 503, "DATABASE_UNAVAILABLE", "The database is unavailable. Try again."
            )

        if validated is None:
            return _error(
                request,
                401,
                "INVALID_API_KEY",
                "The provided API key is invalid or has been revoked.",
            )

        # Attach auth info to request state for downstream use
        request.state.api_key = validated
        request.state.tenant_id = validated.tenant_id
        return await call_next(request)


def require_admin(request: Request) -> ValidatedKey:
    """FastAPI dependency: the caller's key, or 403 if it is not an admin key."""
    key: ValidatedKey = request.state.api_key
    if key.role != "admin":
        raise HTTPException(
            status_code=403,
            detail=ErrorResponse(
                code="INSUFFICIENT_PERMISSIONS",
                message="This endpoint requires admin role.",
                request_id=getattr(request.state, "request_id", None),
            ).model_dump(),
        )
    return key


def is_operator(key: ValidatedKey) -> bool:
    """Whether an admin key may manage tenants other than its own."""
    return key.role == "admin" and key.tenant_id == config.operator_tenant_id


AdminKey = Annotated[ValidatedKey, Depends(require_admin)]
