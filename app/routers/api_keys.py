# EXTENSION POINT: Add new key-management endpoints here.
# Follow the pattern: validate input → call service → handle errors → return typed response.
# Every endpoint in this router requires an admin key (see the router's dependencies).
#
# These handlers are plain `def`, so FastAPI runs their blocking database calls in a thread.

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request

from app.middleware.auth import AdminKey, bearer_scheme, is_operator, require_admin
from app.models.requests import CreateApiKeyRequest
from app.models.responses import ApiKeyCreatedResponse, ApiKeyResponse, ErrorResponse
from app.services.api_key_service import api_key_service

router = APIRouter(
    tags=["api-keys"], dependencies=[Depends(bearer_scheme), Depends(require_admin)]
)
logger = logging.getLogger(__name__)


def _http_error(request: Request, status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail=ErrorResponse(
            code=code,
            message=message,
            request_id=getattr(request.state, "request_id", None),
        ).model_dump(),
    )


@router.post("/v1/keys", response_model=ApiKeyCreatedResponse, status_code=201)
def create_api_key(
    request: CreateApiKeyRequest, http_request: Request, admin: AdminKey
) -> ApiKeyCreatedResponse:
    """Create a new API key. Returns the plaintext key once — it cannot be recovered.

    Admins create keys for their own tenant. Only operators (admin keys in
    OPERATOR_TENANT_ID) can set a different tenant_id.
    """
    tenant_id = request.tenant_id or admin.tenant_id
    if tenant_id != admin.tenant_id and not is_operator(admin):
        raise _http_error(
            http_request,
            403,
            "INSUFFICIENT_PERMISSIONS",
            "Only operator keys can create keys for another tenant.",
        )
    try:
        _plaintext, response = api_key_service.create_key(
            name=request.name, role=request.role, tenant_id=tenant_id
        )
    except Exception as e:
        logger.exception("create_key_failed")
        raise _http_error(
            http_request, 500, "KEY_CREATION_ERROR", "Failed to create API key."
        ) from e
    return response


@router.delete("/v1/keys/{key_id}", status_code=204)
def revoke_api_key(key_id: UUID, http_request: Request, admin: AdminKey) -> None:
    """Revoke an API key. The key immediately stops working.

    A key in another tenant is reported as not found, unless the caller is an operator.
    """
    try:
        revoked = api_key_service.revoke_key(
            str(key_id), None if is_operator(admin) else admin.tenant_id
        )
    except Exception as e:
        logger.exception("revoke_key_failed")
        raise _http_error(
            http_request, 500, "KEY_REVOCATION_ERROR", "Failed to revoke API key."
        ) from e
    if not revoked:
        raise _http_error(
            http_request, 404, "KEY_NOT_FOUND", f"Key {key_id} not found or already revoked."
        )


@router.get("/v1/keys", response_model=list[ApiKeyResponse])
def list_api_keys(http_request: Request, admin: AdminKey) -> list[ApiKeyResponse]:
    """List all API keys for the current tenant."""
    try:
        return api_key_service.list_keys(admin.tenant_id)
    except Exception as e:
        logger.exception("list_keys_failed")
        raise _http_error(
            http_request, 500, "KEY_LIST_ERROR", "Failed to list API keys."
        ) from e
