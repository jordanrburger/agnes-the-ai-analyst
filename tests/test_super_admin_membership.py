from __future__ import annotations

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.auth import super_admin
from app.auth.jwt import create_access_token
from app.auth.super_admin import is_super_admin
from app.resource_types import ResourceType
from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_SUPER_ADMIN_GROUP

MEMBERSHIP_ROUTES: list[tuple[str, str]] = [
    ("PATCH", "/api/admin/groups/{group_id}"),
    ("DELETE", "/api/admin/groups/{group_id}"),
    ("POST", "/api/admin/groups/{group_id}/members"),
    ("DELETE", "/api/admin/groups/{group_id}/members/{user_id}"),
    ("POST", "/api/admin/users/{user_id}/memberships"),
    ("DELETE", "/api/admin/users/{user_id}/memberships/{group_id}"),
    ("POST", "/api/admin/grants"),
    ("PUT", "/api/admin/grants/{grant_id}"),
    ("POST", "/api/admin/grants:batch"),
    ("DELETE", "/api/admin/grants/{grant_id}"),
]

SUPER_ADMIN_MEMBERSHIP_ROUTES: list[tuple[str, str]] = [
    ("GET", "/api/admin/super-admins"),
    ("POST", "/api/admin/super-admins"),
    ("DELETE", "/api/admin/super-admins/{user_id}"),
    ("PUT", "/api/admin/group-sources/okta/config"),
    ("POST", "/api/admin/group-sources/okta/key"),
    ("PUT", "/api/admin/group-sources/okta/state"),
    ("PUT", "/api/admin/group-sources/entra/config"),
    ("PUT", "/api/admin/group-sources/entra/client-secret"),
    ("DELETE", "/api/admin/group-sources/entra/client-secret"),
    ("PUT", "/api/admin/group-sources/entra/state"),
]

GROUP_SOURCE_WRITES = [route for route in SUPER_ADMIN_MEMBERSHIP_ROUTES if "/group-sources/" in route[1]]

ROOT = {"id": "root1", "email": "root@test.com"}


def _auth(user_id: str, email: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_id, email)}"}


ADMIN = _auth("admin1", "admin@test.com")


def _root() -> dict:
    from src.repositories import users_repo

    if users_repo().get_by_id(ROOT["id"]) is None:
        users_repo().create(id=ROOT["id"], email=ROOT["email"], name="Root")
    return _auth(ROOT["id"], ROOT["email"])


def _group(name: str) -> dict:
    from src.repositories import user_groups_repo

    return user_groups_repo().get_by_name(name) or user_groups_repo().create(
        name=name, description="test", created_by="test"
    )


def _super_admin_group() -> dict:
    from src.repositories import user_groups_repo

    return user_groups_repo().ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, "System: super admins")


def _join(user_id: str, group: dict, source: str = "admin") -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source=source, added_by="test")


def _source_of(user_id: str, group: dict) -> str | None:
    from src.repositories import user_group_members_repo

    rows = user_group_members_repo().list_groups_with_meta_for_user(user_id)
    return next((row["source"] for row in rows if row["id"] == group["id"]), None)


def _grant(group: dict, right: ResourceType) -> str:
    from src.repositories import resource_grants_repo

    return resource_grants_repo().create(
        group_id=group["id"], resource_type=right.value, resource_id=right.value, assigned_by="test"
    )


def _listed_while_off(monkeypatch, emails: list[str]) -> None:
    monkeypatch.setattr(super_admin, "access_settings", lambda: {"super_admins": emails})


def _refused(response) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "super_admin_required"


def test_bootstrap_user_is_super_admin(tmp_path, monkeypatch, shared_app, super_admin_on):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")
    response = TestClient(shared_app).post(
        "/auth/bootstrap", json={"email": "first@test.com", "password": "first-password-123"}
    )
    assert response.status_code == 200, response.text
    user_id = response.json()["user_id"]
    assert _source_of(user_id, _super_admin_group()) == "system_seed"
    assert _source_of(user_id, _group(SYSTEM_ADMIN_GROUP)) == "system_seed"
    super_admin_on(["root@test.com"])
    assert is_super_admin(user_id) is True


def test_bootstrap_stays_locked_while_a_super_admin_exists(tmp_path, monkeypatch, shared_app):
    from src.repositories import users_repo

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")
    users_repo().create(id="sa1", email="sa@test.com", name="SA")
    _join("sa1", _super_admin_group(), source="super_admin")
    response = TestClient(shared_app).post("/auth/bootstrap", json={"email": "intruder@test.com"})
    assert response.status_code == 403, response.text


def test_break_glass_grants_super_admin(seeded_app, super_admin_on):
    import cli.commands.admin as admin_cli

    _join("km_admin1", _super_admin_group(), source="admin")
    admin_cli.break_glass_grant_super_admin(email=" KM@test.com ", yes=True)
    assert _source_of("km_admin1", _super_admin_group()) == "cli_break_glass"
    admin_cli.break_glass_grant_super_admin(email="ops@test.com", yes=True)
    from src.repositories import users_repo

    ops = users_repo().get_by_email_ci("ops@test.com")
    assert _source_of(ops["id"], _super_admin_group()) == "cli_break_glass"
    super_admin_on(["root@test.com"])
    assert is_super_admin("km_admin1") is True
    assert is_super_admin(ops["id"]) is True


def test_admin_cannot_add_or_remove_admins(seeded_app, super_admin_on):
    client = seeded_app["client"]
    admin_group = _group(SYSTEM_ADMIN_GROUP)
    gid = admin_group["id"]
    assert (
        client.post(f"/api/admin/groups/{gid}/members", json={"email": "analyst@test.com"}, headers=ADMIN).status_code
        == 201
    )
    assert client.delete(f"/api/admin/groups/{gid}/members/analyst1", headers=ADMIN).status_code == 204

    super_admin_on(["root@test.com"])
    root = _root()
    _join("km_admin1", admin_group)
    _refused(client.post(f"/api/admin/groups/{gid}/members", json={"email": "analyst@test.com"}, headers=ADMIN))
    _refused(client.post("/api/admin/users/analyst1/memberships", json={"group_id": gid}, headers=ADMIN))
    _refused(client.delete(f"/api/admin/groups/{gid}/members/km_admin1", headers=ADMIN))
    _refused(client.delete(f"/api/admin/users/km_admin1/memberships/{gid}", headers=ADMIN))

    assert (
        client.post(f"/api/admin/groups/{gid}/members", json={"email": "analyst@test.com"}, headers=root).status_code
        == 201
    )
    assert client.delete(f"/api/admin/users/analyst1/memberships/{gid}", headers=root).status_code == 204
    assert client.delete(f"/api/admin/groups/{gid}/members/km_admin1", headers=root).status_code == 204


def test_admin_cannot_join_a_group_that_carries_a_right(seeded_app, super_admin_on):
    client = seeded_app["client"]
    auditors = _group("Auditors")
    plain = _group("Data team")
    _grant(auditors, ResourceType.AUDIT_LOG_ACCESS)
    assert (
        client.post(
            f"/api/admin/groups/{auditors['id']}/members", json={"email": "admin@test.com"}, headers=ADMIN
        ).status_code
        == 201
    )
    assert client.delete(f"/api/admin/groups/{auditors['id']}/members/admin1", headers=ADMIN).status_code == 204

    super_admin_on(["root@test.com"])
    _refused(
        client.post(f"/api/admin/groups/{auditors['id']}/members", json={"email": "admin@test.com"}, headers=ADMIN)
    )
    _refused(client.post("/api/admin/users/admin1/memberships", json={"group_id": auditors["id"]}, headers=ADMIN))
    assert (
        client.post(
            f"/api/admin/groups/{plain['id']}/members", json={"email": "admin@test.com"}, headers=ADMIN
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/admin/groups/{auditors['id']}/members", json={"email": "analyst@test.com"}, headers=_root()
        ).status_code
        == 201
    )


def test_admin_cannot_rename_a_group_that_carries_a_right(seeded_app, super_admin_on):
    client = seeded_app["client"]
    auditors = _group("Auditors")
    _grant(auditors, ResourceType.AUDIT_LOG_ACCESS)
    path = f"/api/admin/groups/{auditors['id']}"
    assert client.patch(path, json={"name": "Auditors EU"}, headers=ADMIN).status_code == 200

    super_admin_on([ROOT["email"]])
    _refused(client.patch(path, json={"name": "eng@example.com"}, headers=ADMIN))
    assert client.patch(path, json={"description": "Reads the audit log"}, headers=ADMIN).status_code == 200
    renamed = client.patch(path, json={"name": "Auditors"}, headers=_root())
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Auditors"


@pytest.mark.parametrize(
    "right", [ResourceType.TRANSCRIPT_ACCESS, ResourceType.AUDIT_LOG_ACCESS, ResourceType.FULL_DATA_ACCESS]
)
def test_admin_cannot_grant_or_revoke_a_right(seeded_app, super_admin_on, monkeypatch, right):
    client = seeded_app["client"]
    compliance = _group("Compliance")
    body = {"group_id": compliance["id"], "resource_type": right.value, "resource_id": right.value}
    batch = {"items": [{"op": "create", **body}]}
    root = _root()
    _join(ROOT["id"], _group(SYSTEM_ADMIN_GROUP))

    _listed_while_off(monkeypatch, [ROOT["email"]])
    for headers in (ADMIN, root):
        _refused(client.post("/api/admin/grants", json=body, headers=headers))
        refused = client.post("/api/admin/grants:batch", json=batch, headers=headers)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["items"][0]["error"] == "super_admin_required"

    super_admin_on([ROOT["email"]])
    _refused(client.post("/api/admin/grants", json=body, headers=ADMIN))
    assert client.post("/api/admin/grants:batch", json=batch, headers=ADMIN).status_code == 422
    elsewhere = client.post("/api/admin/grants", json={**body, "resource_id": compliance["id"]}, headers=root)
    assert elsewhere.status_code == 422, elsewhere.text
    assert elsewhere.json()["detail"]["error"] == "right_resource_id"
    created = client.post("/api/admin/grants", json=body, headers=root)
    assert created.status_code == 201, created.text
    grant_id = created.json()["id"]
    _refused(client.put(f"/api/admin/grants/{grant_id}", json={"requirement": "required"}, headers=ADMIN))
    _refused(client.delete(f"/api/admin/grants/{grant_id}", headers=ADMIN))
    revoke = {"items": [{"op": "delete", "grant_id": grant_id}]}
    assert client.post("/api/admin/grants:batch", json=revoke, headers=ADMIN).status_code == 422
    assert client.delete(f"/api/admin/grants/{grant_id}", headers=root).status_code == 204
    assert client.post("/api/admin/grants:batch", json=batch, headers=root).status_code == 200


def test_super_admin_names_another_super_admin(seeded_app, super_admin_on, monkeypatch):
    client = seeded_app["client"]
    group = _super_admin_group()
    root = _root()
    _join(ROOT["id"], _group(SYSTEM_ADMIN_GROUP))
    _listed_while_off(monkeypatch, [ROOT["email"]])
    _refused(client.post("/api/admin/super-admins", json={"email": "km@test.com"}, headers=root))

    super_admin_on([ROOT["email"]])
    _join("km_admin1", group, source="admin")
    assert is_super_admin("km_admin1") is False
    _refused(client.post("/api/admin/super-admins", json={"email": "km@test.com"}, headers=ADMIN))
    added = client.post("/api/admin/super-admins", json={"email": "KM@test.com"}, headers=root)
    assert added.status_code == 201, added.text
    assert added.json()["user_id"] == "km_admin1"
    assert _source_of("km_admin1", group) == super_admin.SUPER_ADMIN_MEMBERSHIP_SOURCE
    assert is_super_admin("km_admin1") is True
    assert client.post("/api/admin/super-admins", json={"email": "km@test.com"}, headers=root).status_code == 409

    listing = client.get("/api/admin/super-admins", headers=root).json()
    rows = {row["email"]: row for row in listing["super_admins"]}
    assert rows["root@test.com"]["listed"] is True
    assert rows["km@test.com"]["listed"] is False
    assert listing["mode"] == "on"

    member = client.post(f"/api/admin/groups/{group['id']}/members", json={"email": "analyst@test.com"}, headers=root)
    assert member.status_code == 201, member.text
    assert is_super_admin("analyst1") is True

    _refused(client.delete("/api/admin/super-admins/km_admin1", headers=ADMIN))
    assert client.delete("/api/admin/super-admins/km_admin1", headers=root).status_code == 204
    assert is_super_admin("km_admin1") is False
    assert client.delete(f"/api/admin/groups/{group['id']}/members/analyst1", headers=root).status_code == 204
    assert is_super_admin("analyst1") is False
    assert client.delete("/api/admin/super-admins/analyst1", headers=root).status_code == 404


def test_listed_super_admin_cannot_be_removed_through_the_api(seeded_app, super_admin_on):
    client = seeded_app["client"]
    group = _super_admin_group()
    root = _root()
    super_admin_on([ROOT["email"], "km@test.com"])
    _join("km_admin1", group, source="super_admin")
    for response in (
        client.delete("/api/admin/super-admins/km_admin1", headers=root),
        client.delete(f"/api/admin/groups/{group['id']}/members/km_admin1", headers=root),
        client.delete(f"/api/admin/users/km_admin1/memberships/{group['id']}", headers=root),
        client.delete(f"/api/admin/super-admins/{ROOT['id']}", headers=root),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["error"] == "super_admin_listed"
    assert is_super_admin("km_admin1") is True


def test_super_admin_group_name_is_reserved(seeded_app, super_admin_on):
    client = seeded_app["client"]
    custom = client.post("/api/admin/groups", json={"name": "Ops"}, headers=ADMIN).json()
    for name in ("Super Admin", " super admin ", "SUPER ADMIN"):
        created = client.post("/api/admin/groups", json={"name": name}, headers=ADMIN)
        assert created.status_code == 409, created.text
        renamed = client.patch(f"/api/admin/groups/{custom['id']}", json={"name": name}, headers=ADMIN)
        assert renamed.status_code == 409, renamed.text
    super_admin_on([ROOT["email"]])
    assert client.post("/api/admin/groups", json={"name": "super admin"}, headers=_root()).status_code == 409


@pytest.mark.parametrize(("method", "path"), GROUP_SOURCE_WRITES)
def test_group_sources_config_is_super_admin_only(seeded_app, super_admin_on, method, path):
    client = seeded_app["client"]
    super_admin_on([ROOT["email"]])
    body = {"enabled": False, "domain": "x", "client_id": "y", "tenant_id": "z", "value": "secret"}
    _refused(client.request(method, path, json=body, headers=ADMIN))
    assert client.get(path.rsplit("/", 1)[0], headers=ADMIN).status_code != 403


def test_group_sources_config_reaches_a_super_admin(seeded_app, super_admin_on):
    client = seeded_app["client"]
    super_admin_on([ROOT["email"]])
    root = _root()
    okta = client.put(
        "/api/admin/group-sources/okta/config", json={"domain": "not a domain", "client_id": "c"}, headers=root
    )
    entra = client.put(
        "/api/admin/group-sources/entra/config", json={"tenant_id": "bad", "client_id": ""}, headers=root
    )
    assert okta.status_code != 403, okta.text
    assert entra.status_code != 403, entra.text


def test_group_payload_shows_content_admin_label(seeded_app, super_admin_on):
    client = seeded_app["client"]
    _super_admin_group()

    def names(headers: dict) -> tuple[dict, dict]:
        groups = {g["name"]: g for g in client.get("/api/admin/groups", headers=headers).json()}
        overview = {g["name"]: g for g in client.get("/api/admin/access-overview", headers=headers).json()["groups"]}
        return groups, overview

    for payload in names(ADMIN):
        assert payload[SYSTEM_ADMIN_GROUP]["display_name"] == "Admin"
        assert SYSTEM_SUPER_ADMIN_GROUP not in payload
    assert client.get("/api/me", headers=ADMIN).json()["is_super_admin"] is True

    super_admin_on([ROOT["email"]])
    root = _root()
    for payload in names(root):
        assert payload[SYSTEM_ADMIN_GROUP]["display_name"] == "Content admin"
        assert payload[SYSTEM_SUPER_ADMIN_GROUP]["display_name"] == "Super admin"
    for payload in names(ADMIN):
        assert payload[SYSTEM_ADMIN_GROUP]["display_name"] == "Content admin"
        assert payload[SYSTEM_ADMIN_GROUP]["super_admin_only"] is True
        assert SYSTEM_SUPER_ADMIN_GROUP not in payload
    assert client.get("/api/me", headers=root).json()["is_super_admin"] is True
    assert client.get("/api/me", headers=ADMIN).json()["is_super_admin"] is False


def test_rights_are_offered_only_to_a_super_admin(seeded_app, super_admin_on):
    client = seeded_app["client"]
    _grant(_group("Compliance"), ResourceType.TRANSCRIPT_ACCESS)
    rights = {right.value for right in super_admin.INTERNAL_DATA_RIGHTS}

    def offered(headers: dict) -> tuple[set, set]:
        overview = client.get("/api/admin/access-overview", headers=headers).json()
        return (
            {r["type_key"] for r in overview["resources"]} & rights,
            {g["resource_type"] for g in overview["grants"]} & rights,
        )

    assert offered(ADMIN) == (set(), set())
    super_admin_on([ROOT["email"]])
    assert offered(ADMIN) == (set(), set())
    assert offered(_root()) == (rights, {ResourceType.TRANSCRIPT_ACCESS.value})


def test_a_synced_membership_of_the_super_admin_group_is_not_listed_as_a_super_admin(seeded_app, super_admin_on):
    client = seeded_app["client"]
    super_admin_on([ROOT["email"]])
    group = _super_admin_group()
    _join("analyst1", group, source="google_sync")
    members = client.get(f"/api/admin/groups/{group['id']}/members", headers=_root())
    assert members.status_code == 200, members.text
    assert "analyst1" not in {m["user_id"] for m in members.json()}
    people = client.get(f"/api/users?group_id={group['id']}", headers=_root()).json()
    assert "analyst1" not in {u["id"] for u in people}
    assert not is_super_admin("analyst1")


def test_newer_synced_members_do_not_push_a_super_admin_off_the_filtered_page(seeded_app, super_admin_on):
    from src.repositories import users_repo

    client = seeded_app["client"]
    super_admin_on([ROOT["email"]])
    group = _super_admin_group()
    _join("analyst1", group, source="super_admin")
    for n in range(3):
        users_repo().create(id=f"synced{n}", email=f"synced{n}@test.com", name=f"Synced {n}")
        _join(f"synced{n}", group, source="google_sync")
    people = client.get(f"/api/users?group_id={group['id']}&limit=2", headers=_root())
    assert people.status_code == 200, people.text
    assert {u["id"] for u in people.json()} == {"analyst1", ROOT["id"]}


def _pat(user_id: str, email: str, scope: str) -> dict:
    import hashlib
    import uuid

    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id, email, token_id=token_id, typ="pat", extra_claims={"scope": scope})
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name=scope,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
    )
    return {"Authorization": f"Bearer {token}"}


def _with_person_token(caller):
    def as_caller(request: Request):
        request.state.token_payload = {"typ": "pat", "scope": "general"}
        return caller

    return as_caller


def test_any_signed_in_person_sees_who_the_super_admins_are(seeded_app, super_admin_on):
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    client = seeded_app["client"]
    path = "/api/me/super-admins"
    analyst = _auth("analyst1", "analyst@test.com")
    assert client.get(path, headers=analyst).json() == {"mode": "off", "super_admins": []}

    root = _root()
    super_admin_on([ROOT["email"], "not-signed-up@test.com"])
    _join("km_admin1", _super_admin_group(), source=super_admin.SUPER_ADMIN_MEMBERSHIP_SOURCE)
    expected = {
        "mode": "on",
        "super_admins": [
            {"name": "KM Admin", "email": "km@test.com"},
            {"name": None, "email": "not-signed-up@test.com"},
            {"name": "Root", "email": "root@test.com"},
        ],
    }
    for headers in (analyst, ADMIN, root, _pat("analyst1", "analyst@test.com", "cli-login")):
        answer = client.get(path, headers=headers)
        assert answer.status_code == 200, answer.text
        assert answer.json() == expected

    chat = create_access_token("analyst1", "analyst@test.com", extra_claims={"scope": "chat"})
    assert client.get(path, headers={"Authorization": f"Bearer {chat}"}).status_code == 403
    service_account = {"id": "svc1", "email": "svc@test.com", "kind": "service"}
    for caller in (service_account, AgentPrincipal.__new__(AgentPrincipal)):
        client.app.dependency_overrides[get_current_user] = _with_person_token(caller)
        try:
            assert client.get(path, headers=analyst).status_code == 403
        finally:
            client.app.dependency_overrides.pop(get_current_user, None)
