from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from app.chat.types import Surface
from src.repositories import (
    agents_repo,
    chat_session_repo,
    mcp_sources_repo,
    per_user_secrets_repo,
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


def _seed(scope: str, *, colleague_granted: bool = False) -> dict:
    tag = uuid.uuid4().hex[:8]
    users = users_repo()
    owner_id, caller_id = f"owner_{tag}", f"colleague_{tag}"
    users.create(id=owner_id, email=f"{owner_id}@test.com", name="Owner")
    users.create(id=caller_id, email=f"{caller_id}@test.com", name="Colleague")
    group = user_groups_repo().create(name=f"runners-{tag}", description="tool group")
    user_group_members_repo().add_member(owner_id, group["id"], source="admin")
    if colleague_granted:
        user_group_members_repo().add_member(caller_id, group["id"], source="admin")
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id, name=f"Tracker {tag}", transport="stdio", command="/bin/true", args=[], scope=scope
    )
    tool_id = f"{source_id}.run"
    tools = tool_registry_repo()
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="run",
        exposed_name=f"run_{tag}",
        mode=PASSTHROUGH,
        description="granted to the owner's group",
    )
    tools.add_grant(tool_id, group["id"])
    if scope == "per_user":
        per_user_secrets_repo().upsert(source_id, owner_id, "owner-personal-token")
    return {
        "owner_id": owner_id,
        "caller_id": caller_id,
        "source_id": source_id,
        "tool_id": tool_id,
        "exposed": f"run_{tag}",
    }


def _principal(seed: dict, *, driven_by: str):
    from app.auth.access import mint_agent_session_jwt
    from app.auth.pat_resolver import resolve_token_to_user

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=seed["owner_id"],
        name="Shared Agent",
        slug=f"shared-{uuid.uuid4().hex[:8]}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    session = chat_session_repo().create_session(
        user_email=f"{seed[driven_by]}@test.com", surface=Surface.WEB, agent_id=agent_id
    )
    principal, _ = resolve_token_to_user(None, mint_agent_session_jwt(session.id))
    return principal


def _forward(seed: dict, caller):
    from app.api.mcp.tools_generator import _forward_with_gates
    from connectors.mcp.client import ToolCallResult

    upstream = AsyncMock(return_value=ToolCallResult(text="ok", data=None, is_error=False))
    with patch("app.api.mcp.tools_generator.call_tool_async", new=upstream):
        text = asyncio.run(
            _forward_with_gates(
                source=mcp_sources_repo().get(seed["source_id"]),
                original_name="run",
                arguments={},
                caller=caller,
                tool_id=seed["tool_id"],
            )
        )
    return text.content[0].text, upstream


def _listed(caller) -> set[str]:
    from app.api.mcp.tools_generator import _allowed_passthrough_names
    from app.api.mcp_passthrough import _visible_passthrough_tools

    streamable = _allowed_passthrough_names(caller)
    rest = {t["exposed_name"] for t in _visible_passthrough_tools(caller)}
    assert streamable == rest
    return streamable


def _modes(monkeypatch, modes: dict[str, str]) -> None:
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda agent_id: dict(modes))


def test_by_default_a_colleague_signs_in_as_themselves(seeded_app):
    seed = _seed("per_user", colleague_granted=True)
    per_user_secrets_repo().upsert(seed["source_id"], seed["caller_id"], "colleague-own-token")
    principal = _principal(seed, driven_by="caller_id")

    assert seed["exposed"] in _listed(principal)
    text, upstream = _forward(seed, principal)
    assert text == "ok"
    assert upstream.await_args.kwargs["caller_user_id"] == seed["caller_id"]


def test_a_colleague_without_their_own_account_is_told_to_connect_it(seeded_app):
    seed = _seed("per_user", colleague_granted=True)
    principal = _principal(seed, driven_by="caller_id")

    assert seed["exposed"] in _listed(principal)
    with pytest.raises(RuntimeError, match="not connected"):
        _forward(seed, principal)


def test_a_colleague_without_their_own_grant_does_not_get_the_tool(seeded_app):
    seed = _seed("per_user")
    per_user_secrets_repo().upsert(seed["source_id"], seed["caller_id"], "colleague-own-token")
    principal = _principal(seed, driven_by="caller_id")

    assert seed["exposed"] not in _listed(principal)
    with pytest.raises(RuntimeError, match="no grant"):
        _forward(seed, principal)


def test_only_me_keeps_the_tools_from_a_colleague(seeded_app, monkeypatch):
    seed = _seed("per_user", colleague_granted=True)
    per_user_secrets_repo().upsert(seed["source_id"], seed["caller_id"], "colleague-own-token")
    _modes(monkeypatch, {seed["source_id"]: "owner_only"})
    principal = _principal(seed, driven_by="caller_id")

    assert seed["exposed"] not in _listed(principal)
    with pytest.raises(RuntimeError, match="personal login"):
        _forward(seed, principal)


def test_my_sign_in_lends_the_owners_login_for_that_connection_only(seeded_app, monkeypatch):
    seed = _seed("per_user", colleague_granted=True)
    kept = _second_personal_source(seed)
    _modes(monkeypatch, {seed["source_id"]: "owner", kept["source_id"]: "owner_only"})
    principal = _principal(seed, driven_by="caller_id")

    assert kept["exposed"] in _listed(_principal(seed, driven_by="owner_id"))
    listed = _listed(principal)
    assert seed["exposed"] in listed
    assert kept["exposed"] not in listed
    text, upstream = _forward(seed, principal)
    assert text == "ok"
    assert upstream.await_args.kwargs["caller_user_id"] == seed["owner_id"]


def test_a_shared_login_source_still_works_for_a_colleague(seeded_app):
    seed = _seed("shared", colleague_granted=True)
    principal = _principal(seed, driven_by="caller_id")

    assert seed["exposed"] in _listed(principal)
    text, _ = _forward(seed, principal)
    assert text == "ok"


def test_the_owner_driving_their_own_agent_keeps_their_sign_in(seeded_app, monkeypatch):
    seed = _seed("per_user")
    _modes(monkeypatch, {seed["source_id"]: "owner_only"})
    principal = _principal(seed, driven_by="owner_id")

    assert seed["exposed"] in _listed(principal)
    text, upstream = _forward(seed, principal)
    assert text == "ok"
    assert upstream.await_args.kwargs["caller_user_id"] == seed["owner_id"]


def test_the_agents_own_credential_is_not_the_owners_sign_in(seeded_app, monkeypatch):
    seed = _seed("per_user", colleague_granted=True)
    _modes(monkeypatch, {seed["source_id"]: "owner_only"})
    principal = _principal(seed, driven_by="caller_id")
    monkeypatch.setattr("src.agent_credentials.agent_mcp_credential", lambda agent_id, source_id: "agent-token")

    assert seed["exposed"] in _listed(principal)


def test_rest_refuses_only_me_with_403(seeded_app, monkeypatch):
    from fastapi import HTTPException

    from app.api.mcp_passthrough import InvokeRequest, invoke_passthrough_tool

    seed = _seed("per_user", colleague_granted=True)
    _modes(monkeypatch, {seed["source_id"]: "owner_only"})
    principal = _principal(seed, driven_by="caller_id")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            invoke_passthrough_tool(
                seed["tool_id"], InvokeRequest(arguments={}), SimpleNamespace(state=SimpleNamespace()), principal
            )
        )
    assert exc.value.status_code == 403
    assert "personal login" in exc.value.detail


def test_an_agent_principal_without_a_known_caller_signs_in_as_nobody():
    from app.api.mcp_policy import caller_authority, sign_in_plan
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal(
        session_id="s", agent_id="missing-agent", owner_user_id="o", owner_email="", intersection={}
    )
    source = {"id": "src", "scope": "per_user", "auth_method": "oauth"}

    assert sign_in_plan(source, caller_authority(principal))[0] is None


def _second_personal_source(seed: dict) -> dict:
    tag = uuid.uuid4().hex[:8]
    source_id = f"src2_{tag}"
    mcp_sources_repo().upsert(
        id=source_id, name=f"Mail {tag}", transport="stdio", command="/bin/true", args=[], scope="per_user"
    )
    tool_id = f"{source_id}.run"
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="run",
        exposed_name=f"mail_{tag}",
        mode=PASSTHROUGH,
        description="granted to the owner's group",
    )
    for group_id in user_group_members_repo().list_groups_for_user(seed["owner_id"]):
        tool_registry_repo().add_grant(tool_id, group_id)
    per_user_secrets_repo().upsert(source_id, seed["owner_id"], "owner-mail-token")
    return {"source_id": source_id, "exposed": f"mail_{tag}"}


def test_the_owners_approvals_list_keeps_their_personal_login_tools(seeded_app):
    from app.api.agent_tool_approvals import _reachable_passthrough_tools

    seed = _seed("per_user")
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=seed["owner_id"],
        name="Narrowed",
        slug=f"narrowed-{uuid.uuid4().hex[:8]}",
        plugins_mode="selected",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )

    reachable = {t["exposed_name"] for t in _reachable_passthrough_tools(agents_repo().get_by_id(agent_id))}

    assert seed["exposed"] in reachable
