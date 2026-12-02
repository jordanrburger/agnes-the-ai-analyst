from __future__ import annotations

import pytest

from app.auth.jwt import create_access_token
from app.resource_types import ResourceType
from tests.test_super_admin_accounts import SUPER_ADMIN_ACCOUNT_ROUTES

pytestmark = pytest.mark.pg_only

ROOT = {"id": "root1", "email": "root@test.com"}

_SIGN_IN_OUTCOMES = {
    ("POST", "/api/users/{user_id}/identity-relink"): 200,
    ("POST", "/api/users/{user_id}/email"): 404,
    ("POST", "/api/users/{user_id}/merge"): 404,
    ("DELETE", "/api/admin/sso/identities/{user_id}"): 404,
    ("DELETE", "/api/admin/group-sources/okta/bindings/{user_id}"): 404,
    ("DELETE", "/api/admin/group-sources/entra/bindings/{user_id}"): 404,
}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("protected accounts need the Postgres app-state backend")


def _root() -> dict:
    from src.repositories import users_repo

    users_repo().create(id=ROOT["id"], email=ROOT["email"], name="Root")
    return _auth(create_access_token(ROOT["id"], ROOT["email"]))


def _refused(response) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "super_admin_required"


@pytest.mark.parametrize(("method", "path"), SUPER_ADMIN_ACCOUNT_ROUTES)
def test_sign_in_account_routes_are_super_admin_for_every_account(
    state_backend, seeded_app_both, super_admin_on, method, path
):
    _skip_unless_pg(state_backend)
    client = seeded_app_both["client"]
    admin = _auth(seeded_app_both["admin_token"])
    url = path.replace("{user_id}", "analyst1")
    expected = _SIGN_IN_OUTCOMES[(method, path)]

    assert client.request(method, url, headers=admin).status_code == expected

    super_admin_on([ROOT["email"]])
    _refused(client.request(method, url, headers=admin))
    allowed = client.request(method, url, headers=_root())
    assert allowed.status_code == expected, allowed.text


def test_service_account_of_a_right_holder_is_protected(state_backend, seeded_app_both, super_admin_on):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    _skip_unless_pg(state_backend)
    client = seeded_app_both["client"]
    admin = _auth(seeded_app_both["admin_token"])
    users_repo().create_service_account(id="svc-held", email="held@service.local", name="Held")
    users_repo().create_service_account(id="svc-plain", email="plain@service.local", name="Plain")
    compliance = user_groups_repo().create(name="Compliance", description="test", created_by="test")
    resource_grants_repo().create(
        group_id=compliance["id"],
        resource_type=ResourceType.TRANSCRIPT_ACCESS.value,
        resource_id=ResourceType.TRANSCRIPT_ACCESS.value,
        assigned_by="test",
    )
    user_group_members_repo().add_member(user_id="svc-held", group_id=compliance["id"], source="admin", added_by="t")

    def mint(account: str, headers: dict):
        return client.post(f"/api/admin/service-accounts/{account}/tokens", json={"name": "ci"}, headers=headers)

    def deactivate(account: str, headers: dict):
        return client.patch(f"/api/admin/service-accounts/{account}", json={"active": False}, headers=headers)

    assert mint("svc-held", admin).status_code == 201

    super_admin_on([ROOT["email"]])
    _refused(mint("svc-held", admin))
    _refused(deactivate("svc-held", admin))
    assert mint("svc-plain", admin).status_code == 201
    assert deactivate("svc-plain", admin).status_code == 200
    root = _root()
    assert mint("svc-held", root).status_code == 201
    assert deactivate("svc-held", root).status_code == 200
