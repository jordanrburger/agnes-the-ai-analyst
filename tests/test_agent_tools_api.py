from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from fastapi import HTTPException

from app.api.agent_runtime import require_agent_self_inspection_principal
from app.auth.jwt import create_access_token
from app.auth.session_principal import AgentPrincipal
from src.agent_scope_intersection import resolve_agent_authority
from src.repositories import (
    agents_repo,
    audit_repo,
    mcp_sources_repo,
    per_user_secrets_repo,
    resource_grants_repo,
    tool_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.tool_registry import PASSTHROUGH


@pytest.fixture(autouse=True)
def _vault_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _user(user_id: str) -> str:
    users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    return create_access_token(user_id, f"{user_id}@test.com")


def _seed(seeded_app, *, scope: str = "shared", colleague_granted: bool = False) -> dict:
    tag = uuid.uuid4().hex[:8]
    owner_id = f"owner_{tag}"
    owner_token = _user(owner_id)
    tool_group = user_groups_repo().create(name=f"runners-{tag}", description="tool group")
    user_group_members_repo().add_member(owner_id, tool_group["id"], source="admin")
    if colleague_granted:
        user_group_members_repo().add_member("analyst1", tool_group["id"], source="admin")
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id, name=f"Runner {tag}", transport="stdio", command="/bin/true", args=[], scope=scope
    )
    tool_id = f"{source_id}.create_run"
    tools = tool_registry_repo()
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="create_run",
        exposed_name=f"runner_create_run_{tag}",
        mode=PASSTHROUGH,
    )
    tools.add_grant(tool_id, tool_group["id"])
    if scope == "per_user":
        per_user_secrets_repo().upsert(source_id, owner_id, "owner-personal-token")
    agent_id = str(uuid.uuid4())
    slug = f"runner-{tag}"
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner_id,
        name="Runner Agent",
        slug=slug,
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    share = user_groups_repo().create(name=f"share-{tag}", description="agent share")
    user_group_members_repo().add_member("analyst1", share["id"], source="admin")
    resource_grants_repo().create(share["id"], "agent", agent_id, assigned_by=owner_id)
    chat = user_groups_repo().create(name=f"chat-{tag}", description="chat access")
    for member in (owner_id, "analyst1"):
        user_group_members_repo().add_member(member, chat["id"], source="admin")
    resource_grants_repo().create(chat["id"], "chat", "chat")
    return {
        "client": seeded_app["client"],
        "admin": _auth(seeded_app["admin_token"]),
        "analyst": _auth(seeded_app["analyst_token"]),
        "owner": _auth(owner_token),
        "owner_id": owner_id,
        "agent_id": agent_id,
        "slug": slug,
        "tool_id": tool_id,
        "source_id": source_id,
    }


def test_the_owner_reads_the_tools_by_slug(seeded_app):
    env = _seed(seeded_app)
    r = env["client"].get(f"/api/v1/agents/{env['slug']}/tools", headers=env["owner"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["check"] == "ok" and body["engine"] == "docker" and body["evaluated_user_id"] is None
    assert [(t["tool_id"], t["status"]) for t in body["tools"]] == [(env["tool_id"], "available")]


def test_an_engine_that_is_not_checked_says_so(seeded_app, monkeypatch):
    env = _seed(seeded_app)
    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "other")
    body = env["client"].get(f"/api/v1/agents/{env['slug']}/tools", headers=env["owner"]).json()
    assert body["check"] == "not_supported" and body["tools"] == []


def test_the_docker_engine_reports_its_real_tools_and_that_every_one_asks_approval(seeded_app, monkeypatch):
    env = _seed(seeded_app)
    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    body = env["client"].get(f"/api/v1/agents/{env['slug']}/tools", headers=env["owner"]).json()
    assert body["check"] == "ok" and body["engine"] == "docker"
    assert [(t["tool_id"], t["status"], t["asks_approval"]) for t in body["tools"]] == [
        (env["tool_id"], "available", True)
    ]


def test_an_unknown_surface_is_refused(seeded_app):
    env = _seed(seeded_app)
    r = env["client"].get(f"/api/v1/agents/{env['slug']}/tools?surface=paper", headers=env["owner"])
    assert r.status_code == 422


def test_a_grantee_reads_by_id_and_a_credential_gap_reads_as_limited(seeded_app):
    env = _seed(seeded_app, scope="per_user", colleague_granted=True)
    r = env["client"].get(f"/api/v1/agents/{env['agent_id']}/tools", headers=env["analyst"])
    assert r.status_code == 200, r.text
    (tool,) = r.json()["tools"]
    assert tool["status"] == "limited" and tool["code"] == "credential_missing"


def test_a_grantee_cannot_use_the_owners_slug_and_a_stranger_gets_nothing(seeded_app):
    env = _seed(seeded_app)
    by_slug = env["client"].get(f"/api/v1/agents/{env['slug']}/tools", headers=env["analyst"])
    assert by_slug.status_code == 404 and by_slug.json()["detail"]["code"] == "agent_not_found"
    stranger = _auth(_user(f"stranger_{uuid.uuid4().hex[:6]}"))
    gone = env["client"].get(f"/api/v1/agents/{env['agent_id']}/tools", headers=stranger)
    assert gone.status_code == 404


def _principal(env: dict, caller_id: str | None = None) -> AgentPrincipal:
    agent = agents_repo().get_by_id(env["agent_id"])
    owner = users_repo().get_by_id(env["owner_id"])
    return AgentPrincipal(
        session_id="session-1",
        agent_id=env["agent_id"],
        owner_user_id=env["owner_id"],
        owner_email=owner["email"],
        intersection=resolve_agent_authority(agent["id"]),
        caller_user_id=caller_id or env["owner_id"],
        caller_email=owner["email"],
    )


def test_an_agent_inspects_only_itself(seeded_app):
    env = _seed(seeded_app)
    principal = _principal(env)
    own = require_agent_self_inspection_principal(env["agent_id"], None, principal, None)
    assert own.agent["id"] == env["agent_id"] and own.viewer == "owner"
    assert own.authority is not None and own.authority.restricted is True
    by_slug = require_agent_self_inspection_principal(env["slug"], None, principal, None)
    assert by_slug.agent["id"] == env["agent_id"]
    with pytest.raises(HTTPException) as other:
        require_agent_self_inspection_principal(str(uuid.uuid4()), None, principal, None)
    assert other.value.status_code == 403 and other.value.detail == {"code": "agent_self_only"}


def test_an_agent_driven_by_a_colleague_is_inspected_as_that_colleague(seeded_app):
    env = _seed(seeded_app, colleague_granted=True)
    inspection = require_agent_self_inspection_principal(
        env["agent_id"], None, _principal(env, caller_id="analyst1"), None
    )
    assert inspection.person_id == "analyst1" and inspection.viewer == "person"


def test_a_non_admin_cannot_use_the_admin_view(seeded_app):
    env = _seed(seeded_app)
    r = env["client"].get(f"/api/admin/agents/{env['agent_id']}/tools?user={env['owner_id']}", headers=env["analyst"])
    assert r.status_code == 403


def test_the_admin_view_refuses_what_it_cannot_evaluate(seeded_app):
    env = _seed(seeded_app)
    get = env["client"].get
    missing_agent = get(f"/api/admin/agents/nope/tools?user={env['owner_id']}", headers=env["admin"])
    assert missing_agent.status_code == 404 and missing_agent.json()["detail"]["code"] == "agent_not_found"
    missing_user = get(f"/api/admin/agents/{env['agent_id']}/tools?user=nobody", headers=env["admin"])
    assert missing_user.status_code == 404 and missing_user.json()["detail"]["code"] == "user_not_found"
    users_repo().create(id="gone_user", email="gone_user@test.com", name="Gone")
    users_repo().update("gone_user", active=False)
    inactive = get(f"/api/admin/agents/{env['agent_id']}/tools?user=gone_user", headers=env["admin"])
    assert inactive.status_code == 409 and inactive.json()["detail"]["code"] == "user_inactive"
    users_repo().create(id="outsider", email="outsider@test.com", name="Outsider")
    outsider = get(f"/api/admin/agents/{env['agent_id']}/tools?user=outsider@test.com", headers=env["admin"])
    assert outsider.status_code == 409
    assert outsider.json()["detail"]["code"] == "agent_not_runnable_by_user"


def test_the_admin_view_equals_the_persons_own_view_and_is_audited_once(seeded_app, monkeypatch):
    env = _seed(seeded_app, scope="per_user", colleague_granted=True)
    upstream = AsyncMock()
    monkeypatch.setattr("app.api.mcp.tools_generator.call_tool_async", upstream)
    monkeypatch.setattr("app.api.mcp_passthrough.call_tool_async", upstream)

    own = env["client"].get(f"/api/v1/agents/{env['agent_id']}/tools", headers=env["analyst"]).json()
    seen = env["client"].get(f"/api/admin/agents/{env['agent_id']}/tools?user=analyst@test.com", headers=env["admin"])
    assert seen.status_code == 200, seen.text
    body = seen.json()
    assert body["evaluated_user_id"] == "analyst1"
    for key in ("checked_at", "evaluated_user_id"):
        body.pop(key)
        own.pop(key)
    assert body == own
    upstream.assert_not_awaited()
    rows, _ = audit_repo().query(action_in=["admin.agent_tools_inspect"])
    assert len(rows) == 1 and rows[0]["resource"] == f"agent:{env['agent_id']}"


def test_the_admin_view_does_not_change_the_admins_own_authority(seeded_app):
    from app.auth.access import is_user_admin

    env = _seed(seeded_app)
    assert is_user_admin("admin1") is True
    r = env["client"].get(f"/api/admin/agents/{env['agent_id']}/tools?user={env['owner_id']}", headers=env["admin"])
    assert r.status_code == 200
    assert is_user_admin("admin1") is True


def test_the_admin_view_refuses_a_person_without_chat_access(seeded_app):
    env = _seed(seeded_app)
    _user("nochat")
    share = user_groups_repo().create(name=f"nochat-{uuid.uuid4().hex[:6]}", description="agent share")
    user_group_members_repo().add_member("nochat", share["id"], source="admin")
    resource_grants_repo().create(share["id"], "agent", env["agent_id"], assigned_by=env["owner_id"])
    r = env["client"].get(f"/api/admin/agents/{env['agent_id']}/tools?user=nochat", headers=env["admin"])
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "agent_not_runnable_by_user"
