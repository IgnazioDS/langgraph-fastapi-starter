import pytest
from httpx import AsyncClient

from tests.conftest import HeaderFactory


async def test_create_key_returns_working_plaintext(
    client: AsyncClient, admin_key_header: dict[str, str]
) -> None:
    response = await client.post(
        "/v1/keys", json={"name": "test-key", "role": "user"}, headers=admin_key_header
    )
    assert response.status_code == 201
    body = response.json()
    assert (body["name"], body["role"], body["tenant_id"]) == ("test-key", "user", "default")
    assert body["key"].startswith("sk-")

    check = await client.get(
        "/health/detailed", headers={"Authorization": f"Bearer {body['key']}"}
    )
    assert check.status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/v1/keys"),
        ("GET", "/v1/keys"),
        ("DELETE", "/v1/keys/00000000-0000-0000-0000-000000000000"),
    ],
)
async def test_key_endpoints_require_admin(
    client: AsyncClient, user_key_header: dict[str, str], method: str, path: str
) -> None:
    response = await client.request(method, path, json={"name": "x"}, headers=user_key_header)
    assert response.status_code == 403
    assert response.json()["code"] == "INSUFFICIENT_PERMISSIONS"


async def test_missing_auth_returns_401(client: AsyncClient) -> None:
    response = await client.post("/v1/keys", json={"name": "test"})
    assert response.status_code == 401
    assert response.json()["code"] == "MISSING_API_KEY"
    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_revoked_key_stops_working(
    client: AsyncClient, admin_key_header: dict[str, str]
) -> None:
    created = (
        await client.post("/v1/keys", json={"name": "to-revoke"}, headers=admin_key_header)
    ).json()
    path = f"/v1/keys/{created['id']}"
    assert (await client.delete(path, headers=admin_key_header)).status_code == 204
    assert (await client.delete(path, headers=admin_key_header)).status_code == 404

    response = await client.get(
        "/health/detailed", headers={"Authorization": f"Bearer {created['key']}"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_API_KEY"


async def test_revoke_rejects_malformed_id(
    client: AsyncClient, admin_key_header: dict[str, str]
) -> None:
    response = await client.delete("/v1/keys/not-a-uuid", headers=admin_key_header)
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_tenant_admin_is_confined_to_its_tenant(
    client: AsyncClient, auth_header: HeaderFactory, admin_key_header: dict[str, str]
) -> None:
    acme = auth_header("admin", "acme")

    # Defaults to its own tenant, and cannot choose another
    own = await client.post("/v1/keys", json={"name": "own"}, headers=acme)
    assert own.json()["tenant_id"] == "acme"
    other = await client.post(
        "/v1/keys", json={"name": "x", "role": "admin", "tenant_id": "default"}, headers=acme
    )
    assert other.status_code == 403

    # Cannot revoke another tenant's key
    victim = (
        await client.post("/v1/keys", json={"name": "victim"}, headers=admin_key_header)
    ).json()
    response = await client.delete(f"/v1/keys/{victim['id']}", headers=acme)
    assert response.status_code == 404
    assert response.json()["code"] == "KEY_NOT_FOUND"

    # Only sees its own keys
    listed = (await client.get("/v1/keys", headers=acme)).json()
    assert {k["tenant_id"] for k in listed} == {"acme"}


async def test_operator_manages_every_tenant(
    client: AsyncClient, admin_key_header: dict[str, str]
) -> None:
    created = await client.post(
        "/v1/keys", json={"name": "app", "tenant_id": "customer-1"}, headers=admin_key_header
    )
    assert created.status_code == 201
    assert created.json()["tenant_id"] == "customer-1"
    response = await client.delete(f"/v1/keys/{created.json()['id']}", headers=admin_key_header)
    assert response.status_code == 204
