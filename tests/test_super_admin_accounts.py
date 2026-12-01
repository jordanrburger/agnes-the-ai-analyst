from __future__ import annotations

from contextlib import contextmanager

import pytest
from fastapi import HTTPException

from app.auth import super_admin
from app.auth.jwt import create_access_token
from app.resource_types import ResourceType
from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_SUPER_ADMIN_GROUP

ACCOUNT_ROUTES: list[tuple[str, str]] = [
    ("POST", "/api/users"),
    ("PATCH", "/api/users/{user_id}"),
    ("DELETE", "/api/users/{user_id}"),
    ("POST", "/api/users/{user_id}/reset-password"),
    ("POST", "/api/users/{user_id}/set-password"),
    ("POST", "/api/users/{user_id}/deactivate"),
    ("POST", "/api/users/{user_id}/activate"),
    ("DELETE", "/auth/admin/tokens/{token_id}"),
    ("POST", "/api/admin/users/{user_id}/revoke-sessions"),
    ("POST", "/api/admin/service-accounts/{service_account_id}/tokens"),
    ("PATCH", "/api/admin/service-accounts/{service_account_id}"),
]

SUPER_ADMIN_ACCOUNT_ROUTES: list[tuple[str, str]] = [
    ("POST", "/api/users/{user_id}/identity-relink"),
    ("POST", "/api/users/{user_id}/email"),
    ("POST", "/api/users/{user_id}/merge"),
    ("DELETE", "/api/admin/sso/identities/{user_id}"),
    ("DELETE", "/api/admin/group-sources/okta/bindings/{user_id}"),
    ("DELETE", "/api/admin/group-sources/entra/bindings/{user_id}"),
]

PROTECTED_ACCOUNT_WRITES: dict[tuple[str, str], int] = {
    ("PATCH", "/api/users/{user_id}"): 200,
    ("DELETE", "/api/users/{user_id}"): 204,
    ("POST", "/api/users/{user_id}/reset-password"): 200,
    ("POST", "/api/users/{user_id}/set-password"): 204,
    ("POST", "/api/users/{user_id}/deactivate"): 200,
    ("POST", "/api/users/{user_id}/activate"): 200,
    ("DELETE", "/auth/admin/tokens/{token_id}"): 204,
    ("POST", "/api/admin/users/{user_id}/revoke-sessions"): 200,
    ("POST", "/api/admin/agents/{agent_id}/transfer-ownership"): 200,
    ("POST", "/api/admin/artifacts/{artifact_id}/transfer-ownership"): 418,
}

_BODIES = {
    ("PATCH", "/api/users/{user_id}"): {"active": False},
    ("POST", "/api/users/{user_id}/set-password"): {"password": "a-new-password-123"},
    ("POST", "/api/admin/agents/{agent_id}/transfer-ownership"): {"new_owner_user_id": "analyst1"},
    ("POST", "/api/admin/artifacts/{artifact_id}/transfer-ownership"): {"new_owner_user_id": "analyst1"},
}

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


def _join(user_id: str, group: dict, source: str = "admin") -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source=source, added_by="test")


def _hold_transcript_access(*user_ids: str) -> None:
    from src.repositories import resource_grants_repo

    compliance = _group("Compliance")
    resource_grants_repo().create(
        group_id=compliance["id"],
        resource_type=ResourceType.TRANSCRIPT_ACCESS.value,
        resource_id=ResourceType.TRANSCRIPT_ACCESS.value,
        assigned_by="test",
    )
    for user_id in user_ids:
        _join(user_id, compliance)


def _refused(response, detail: str = "super_admin_required") -> None:
    assert response.status_code == (409 if detail == "link_needs_super_admin" else 403), response.text
    assert response.json()["detail"] == detail


def _email_configured(monkeypatch, sent: list) -> None:
    from app.auth.providers import password

    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setattr(password, "_send_mail", lambda to, *args, **kwargs: sent.append(to) or True)


def _no_email(monkeypatch) -> None:
    monkeypatch.delenv("SMTP_HOST", raising=False)


class _LockedRowStub:
    def execute(self, statement, *args, **kwargs):
        assert str(statement).lstrip().upper().startswith("SELECT") and "FOR UPDATE" in str(statement).upper()
        return self

    def first(self):
        return ("locked",)


class _EngineStub:
    @contextmanager
    def begin(self):
        yield _LockedRowStub()


class _ArtifactsStub:
    engine = _EngineStub()

    @contextmanager
    def reach_lock(self, artifact_id: str):
        yield

    def get(self, artifact_id: str) -> dict:
        return {"id": artifact_id, "owner_user_id": artifact_id.removeprefix("art-")}

    def share_user_ids(self, artifact_id: str) -> list:
        raise HTTPException(status_code=418, detail="past_the_guard")


def _owned_things(client, *user_ids: str) -> None:
    from app.api.artifacts_admin import _repo as artifacts_repo_dependency
    from src.repositories import access_token_repo, agents_repo

    for user_id in user_ids:
        access_token_repo().create(
            id=f"tok-{user_id}", user_id=user_id, name="t", token_hash=f"h-{user_id}", prefix="p"
        )
        agents_repo().create(
            id=f"agent-{user_id}", owner_user_id=user_id, name="Helper", slug=f"helper-{user_id}", status="ready"
        )
    client.app.dependency_overrides[artifacts_repo_dependency] = _ArtifactsStub


def _call(client, method: str, path: str, user_id: str, headers: dict):
    url = (
        path.replace("{user_id}", user_id)
        .replace("{token_id}", f"tok-{user_id}")
        .replace("{agent_id}", f"agent-{user_id}")
        .replace("{artifact_id}", f"art-{user_id}")
    )
    return client.request(method, url, json=_BODIES.get((method, path)), headers=headers)


def test_reset_link_never_returned_to_an_admin(seeded_app, super_admin_on, monkeypatch):
    from src.repositories import users_repo

    client = seeded_app["client"]
    _no_email(monkeypatch)
    today = client.post("/api/users/analyst1/reset-password", headers=ADMIN)
    assert today.status_code == 200, today.text
    assert today.json()["reset_url"]

    super_admin_on([ROOT["email"]])
    users_repo().update(id="analyst1", reset_token=None)
    _refused(client.post("/api/users/analyst1/reset-password", headers=ADMIN), "link_needs_super_admin")
    assert users_repo().get_by_id("analyst1")["reset_token"] is None

    sent: list = []
    _email_configured(monkeypatch, sent)
    emailed = client.post("/api/users/analyst1/reset-password", headers=ADMIN)
    assert emailed.status_code == 200, emailed.text
    assert emailed.json() == {"email": "analyst@test.com", "reset_url": None, "email_sent": True}
    assert sent == ["analyst@test.com"]


def test_invite_link_never_returned_to_an_admin(seeded_app, super_admin_on, monkeypatch):
    from src.repositories import users_repo

    client = seeded_app["client"]
    _no_email(monkeypatch)
    today = client.post("/api/users", json={"email": "today@test.com", "name": "T", "send_invite": True}, headers=ADMIN)
    assert today.status_code == 201, today.text
    assert today.json()["invite_url"]

    super_admin_on([ROOT["email"]])
    body = {"email": "new@test.com", "name": "New", "send_invite": True}
    _refused(client.post("/api/users", json=body, headers=ADMIN), "link_needs_super_admin")
    assert users_repo().get_by_email_ci("new@test.com") is None

    sent: list = []
    _email_configured(monkeypatch, sent)
    created = client.post("/api/users", json=body, headers=ADMIN)
    assert created.status_code == 201, created.text
    assert created.json()["invite_url"] is None
    assert created.json()["invite_email_sent"] is True
    assert sent == ["new@test.com"]


def test_super_admin_gets_the_link_without_email(seeded_app, super_admin_on, monkeypatch):
    client = seeded_app["client"]
    _no_email(monkeypatch)
    super_admin_on([ROOT["email"]])
    root = _root()
    reset = client.post("/api/users/analyst1/reset-password", headers=root)
    assert reset.status_code == 200, reset.text
    assert reset.json()["reset_url"]
    assert reset.json()["email_sent"] is False
    invite = client.post("/api/users", json={"email": "new@test.com", "name": "N", "send_invite": True}, headers=root)
    assert invite.status_code == 201, invite.text
    assert invite.json()["invite_url"]


def test_set_password_for_others_is_super_admin_only(seeded_app, super_admin_on):
    client = seeded_app["client"]
    body = {"password": "a-new-password-123"}
    assert client.post("/api/users/analyst1/set-password", json=body, headers=ADMIN).status_code == 204

    super_admin_on([ROOT["email"]])
    _refused(client.post("/api/users/analyst1/set-password", json=body, headers=ADMIN))
    assert client.post("/api/users/admin1/set-password", json=body, headers=ADMIN).status_code == 204
    assert client.post("/api/users/analyst1/set-password", json=body, headers=_root()).status_code == 204


@pytest.mark.parametrize(
    ("method", "path", "status"), [(*route, status) for route, status in PROTECTED_ACCOUNT_WRITES.items()]
)
def test_protected_account_writes_are_super_admin_only(seeded_app, super_admin_on, method, path, status):
    client = seeded_app["client"]
    _hold_transcript_access("km_admin1", "viewer1")
    _owned_things(client, "km_admin1", "viewer1")

    today = _call(client, method, path, "viewer1", ADMIN)
    assert today.status_code == status, today.text

    super_admin_on([ROOT["email"]])
    _refused(_call(client, method, path, "km_admin1", ADMIN))
    allowed = _call(client, method, path, "km_admin1", _root())
    assert allowed.status_code == status, allowed.text


def test_super_admin_account_is_protected(seeded_app, super_admin_on):
    client = seeded_app["client"]
    super_admin_on([ROOT["email"]])
    _root()
    _refused(client.post(f"/api/users/{ROOT['id']}/reset-password", headers=ADMIN))
    _refused(client.post(f"/api/users/{ROOT['id']}/deactivate", headers=ADMIN))
    _refused(client.delete(f"/api/users/{ROOT['id']}", headers=ADMIN))


def test_listed_email_cannot_be_prepared_by_an_admin(seeded_app, monkeypatch):
    from src.repositories import users_repo

    client = seeded_app["client"]
    monkeypatch.setattr(super_admin, "access_settings", lambda: {"super_admins": ["listed@test.com", ROOT["email"]]})
    assert super_admin.super_admin_mode() is False
    for send_invite in (False, True):
        body = {"email": " Listed@test.com", "name": "L", "send_invite": send_invite}
        _refused(client.post("/api/users", json=body, headers=ADMIN))
    assert users_repo().get_by_email_ci("listed@test.com") is None

    users_repo().create(id="listed1", email="listed@test.com", name="Listed")
    _refused(client.post("/api/users/listed1/reset-password", headers=ADMIN))
    _refused(client.post("/api/users/listed1/set-password", json={"password": "a-new-password-123"}, headers=ADMIN))
    _refused(client.post("/api/users/listed1/identity-relink", headers=ADMIN))
    _refused(client.delete("/api/admin/sso/identities/listed1", headers=ADMIN))

    root = _root()
    _join(ROOT["id"], _group(SYSTEM_ADMIN_GROUP))
    assert client.post("/api/users/listed1/reset-password", headers=root).status_code == 200
    users_repo().delete("listed1")
    created = client.post("/api/users", json={"email": "listed@test.com", "name": "L"}, headers=root)
    assert created.status_code == 201, created.text


def test_user_payload_hides_super_admin_and_labels_content_admin(seeded_app, super_admin_on):
    from src.repositories import user_groups_repo

    client = seeded_app["client"]
    group = user_groups_repo().ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, "System: super admins")
    _join("km_admin1", _group(SYSTEM_ADMIN_GROUP))
    _join("km_admin1", group, source="system_seed")

    def chips(headers: dict) -> dict:
        listed = {u["id"]: u for u in client.get("/api/users", headers=headers).json()}
        single = client.get("/api/users/km_admin1", headers=headers).json()
        assert listed["km_admin1"]["groups"] == single["groups"]
        return {g["name"]: g["display_name"] for g in single["groups"]}

    def members(headers: dict) -> list:
        return [u["id"] for u in client.get(f"/api/users?group_id={group['id']}", headers=headers).json()]

    off = chips(ADMIN)
    assert SYSTEM_SUPER_ADMIN_GROUP not in off
    assert off[SYSTEM_ADMIN_GROUP] == "Admin"
    assert members(ADMIN) == []

    super_admin_on([ROOT["email"]])
    on = chips(ADMIN)
    assert SYSTEM_SUPER_ADMIN_GROUP not in on
    assert on[SYSTEM_ADMIN_GROUP] == "Content admin"
    assert members(ADMIN) == []
    root = _root()
    assert chips(root)[SYSTEM_SUPER_ADMIN_GROUP] == "Super admin"
    assert sorted(members(root)) == ["km_admin1", "root1"]
