from __future__ import annotations

import hashlib
import re
import time
import uuid
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute

from tests.db_pg.test_artifacts_api_pg import _auth, _other_user

pytestmark = pytest.mark.pg_only

MARKER = "PRIVATE-PLAN-MARKER"
ROUTE_PARAM = re.compile(r"\{(\w+)(?::\w+)?\}")


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setattr("src.artifacts.access_request_notify.notify_owner", lambda request_id: None)
    monkeypatch.setattr("src.artifacts.share_notify.notify_new_grantees", lambda artifact, diff, *, sharer: None)


def _admin_pat(surface: str) -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token("admin1", "admin@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id="admin1",
        name=f"{surface}-pat",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
    )
    return _auth(token)


def _issued_token(claims: dict) -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import oauth_clients_repo

    token = create_access_token(
        "admin1",
        "admin@test.com",
        expires_delta=timedelta(hours=1),
        token_id=uuid.uuid4().hex,
        typ="session",
        extra_claims=claims,
    )
    oauth_clients_repo().save_access_token(
        token=token,
        client_id="test-connector",
        scopes=[],
        expires_at=int(time.time()) + 3600,
        subject="admin1",
    )
    return _auth(token)


def _connector_token() -> dict:
    return _issued_token({"scope": "mcp-oauth"})


def _kai_engine_token() -> dict:
    return _issued_token({"scope": "mcp-oauth", "chat_session_id": "session-1"})


def _closed_sandbox_token() -> dict:
    from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM

    return _issued_token({"scope": "chat", "chat_session_id": "session-2", ADMIN_GATE_CLOSED_CLAIM: True})


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    client = seeded_app_both["client"]
    owner = _auth(seeded_app_both["analyst_token"])
    created = client.post(
        "/api/artifacts",
        json={"markdown": f"# {MARKER}\n\nbody", "title": MARKER},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    return {
        "client": client,
        "owner": owner,
        "session": _auth(seeded_app_both["admin_token"]),
        "other": _auth(_other_user(state_backend)),
        "artifact": created.json(),
    }


@pytest.mark.parametrize(
    "credential",
    [lambda: _admin_pat("stack"), _connector_token, _kai_engine_token, _closed_sandbox_token],
    ids=["stack_pat", "connector", "kai_engine", "closed_sandbox"],
)
def test_stack_admin_cannot_read_or_change_someone_elses_private_artifact(env, credential):
    client, artifact_id = env["client"], env["artifact"]["id"]
    stack = credential()

    assert client.get(f"/api/artifacts/{artifact_id}", headers=stack).status_code == 404
    assert client.get(f"/api/artifacts/{artifact_id}/content", headers=stack).status_code == 404
    refused_list = client.get("/api/artifacts", params={"view": "instance"}, headers=stack)
    assert refused_list.status_code == 403
    assert refused_list.json()["detail"]["error"] == "admin_required"
    assert MARKER not in client.get("/api/artifacts", headers=stack).text
    assert (
        client.patch(f"/api/artifacts/{artifact_id}", json={"readership_enabled": True}, headers=stack).status_code
        == 404
    )
    share = client.put(f"/api/sharing/artifact/{artifact_id}", json={"group_ids": ["everyone"]}, headers=stack)
    assert share.status_code == 404
    assert client.get(f"/api/sharing/artifact/{artifact_id}", headers=env["owner"]).json()["group_ids"] == []


def test_stack_pat_cannot_see_or_approve_access_requests(env):
    client, artifact = env["client"], env["artifact"]
    stack = _admin_pat("stack")

    request = client.post(
        "/api/artifacts/access-requests",
        json={"share_id": artifact["share_id"], "message": "please"},
        headers=stack,
    )
    assert request.status_code == 201, request.text
    assert MARKER not in client.get("/api/artifacts/access-requests", headers=stack).text
    decision = client.post(
        f"/api/artifacts/access-requests/{request.json()['id']}/decision",
        json={"decision": "approve"},
        headers=stack,
    )
    assert decision.status_code == 404
    assert client.get(f"/api/sharing/artifact/{artifact['id']}", headers=env["owner"]).json()["users"] == []


@pytest.mark.parametrize("credential", ["session", "full_pat"])
def test_full_admin_credential_keeps_the_admin_level(env, credential):
    client, artifact_id = env["client"], env["artifact"]["id"]
    admin = env["session"] if credential == "session" else _admin_pat("all")

    assert client.get(f"/api/artifacts/{artifact_id}/content", headers=admin).status_code == 200
    assert MARKER in client.get("/api/artifacts", params={"view": "instance"}, headers=admin).text
    assert (
        client.patch(f"/api/artifacts/{artifact_id}", json={"readership_enabled": True}, headers=admin).status_code
        == 200
    )
    share = client.put(f"/api/sharing/artifact/{artifact_id}", json={"group_ids": ["everyone"]}, headers=admin)
    assert share.status_code == 200, share.text


def test_every_artifact_route_treats_a_stack_admin_like_a_person_without_access(env, shared_app, monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda *args, **kwargs: True)
    client, artifact_id = env["client"], env["artifact"]["id"]
    stack = _admin_pat("stack")
    routes = sorted(
        (method, route.path)
        for route in shared_app.routes
        if isinstance(route, APIRoute)
        and route.path.startswith("/api/")
        and not route.path.startswith("/api/admin/")
        and ("artifact_id" in route.param_convertors or route.path.startswith("/api/sharing/{resource_type}/"))
        for method in route.methods - {"HEAD", "OPTIONS"}
    )
    assert ("GET", "/api/artifacts/{artifact_id}") in routes
    fill = {"artifact_id": artifact_id, "resource_id": artifact_id, "resource_type": "artifact"}

    wider = []
    for method, path in routes:
        url = ROUTE_PARAM.sub(lambda m: fill.get(m[1], "1"), path)
        as_person = client.request(method, url, json={}, headers=env["other"])
        as_stack_admin = client.request(method, url, json={}, headers=stack)
        if as_stack_admin.status_code != as_person.status_code or MARKER in as_stack_admin.text:
            wider.append((method, path, as_person.status_code, as_stack_admin.status_code))
    assert wider == []
