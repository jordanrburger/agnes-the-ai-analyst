from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from mcp.server.mcpserver import MCPServer

import app.api.mcp_streamable as ms
from app.chat.types import Surface
from src.repositories import (
    agents_repo,
    chat_session_repo,
    mcp_sources_repo,
    tool_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.tool_registry import PASSTHROUGH


class _Access:
    def __init__(self, token: str) -> None:
        self.token = token


def _seed(tag: str) -> dict:
    users = users_repo()
    owner_id, owner_email = f"owner_{tag}", f"owner_{tag}@test.com"
    caller_id, caller_email = f"colleague_{tag}", f"colleague_{tag}@test.com"
    users.create(id=owner_id, email=owner_email, name="Owner")
    users.create(id=caller_id, email=caller_email, name="Colleague")
    group = user_groups_repo().create(name=f"runners-{tag}", description="tool group")
    user_group_members_repo().add_member(owner_id, group["id"], source="admin")
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(id=source_id, name=f"up-{tag}", transport="stdio", command="/bin/true", args=[])
    tool_id = f"up-{tag}.run"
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
    return {
        "owner_id": owner_id,
        "owner_email": owner_email,
        "caller_id": caller_id,
        "caller_email": caller_email,
        "source_id": source_id,
        "tool_id": tool_id,
        "exposed": f"run_{tag}",
    }


def _add_personal_login_tool(seed: dict) -> dict:
    tag = uuid.uuid4().hex[:8]
    source_id = f"personal_{tag}"
    mcp_sources_repo().upsert(
        id=source_id, name=f"personal-{tag}", transport="stdio", command="/bin/true", args=[], scope="per_user"
    )
    tool_id = f"personal-{tag}.read"
    tools = tool_registry_repo()
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="read",
        exposed_name=f"read_{tag}",
        mode=PASSTHROUGH,
        description="signs in with each user's own login",
    )
    for group_id in user_group_members_repo().list_groups_for_user(seed["owner_id"]):
        tools.add_grant(tool_id, group_id)
    return {"source_id": source_id, "tool_id": tool_id, "exposed": f"read_{tag}"}


def _agent_session(seed: dict, *, connections_mode: str = "all", driver_email: str | None = None) -> tuple[str, str]:
    from app.auth.access import mint_agent_session_jwt

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=seed["owner_id"],
        name="Shared Agent",
        slug=f"shared-{uuid.uuid4().hex[:8]}",
        plugins_mode="all",
        connections_mode=connections_mode,
        tables_mode="all",
        memory_mode="all",
    )
    session = chat_session_repo().create_session(
        user_email=driver_email or seed["caller_email"], surface=Surface.WEB, agent_id=agent_id
    )
    return agent_id, mint_agent_session_jwt(session.id)


def _upstream():
    from connectors.mcp.client import ToolCallResult

    return patch(
        "app.api.mcp.tools_generator.call_tool_async",
        new=AsyncMock(return_value=ToolCallResult(text="ok", data=None, is_error=False)),
    )


def _forward(seed: dict, caller):
    from app.api.mcp.tools_generator import _forward_with_gates

    source = mcp_sources_repo().get(seed["source_id"])
    return asyncio.run(
        _forward_with_gates(
            source=source,
            original_name="run",
            arguments={},
            caller=caller,
            tool_id=seed["tool_id"],
        )
    )


def test_agent_session_token_resolves_to_the_owner_derived_principal(seeded_app, monkeypatch):
    from app.auth.session_principal import AgentPrincipal

    seed = _seed(uuid.uuid4().hex[:8])
    agent_id, token = _agent_session(seed)
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))

    principal = ms._current_passthrough_caller()

    assert isinstance(principal, AgentPrincipal)
    assert principal.agent_id == agent_id
    assert principal.owner_user_id == seed["owner_id"]
    assert principal.caller_user_id == seed["caller_id"]


def test_shared_agent_session_lists_and_calls_the_owners_granted_tools(seeded_app, monkeypatch):
    from app.api.mcp.tools_generator import _allowed_passthrough_names

    seed = _seed(uuid.uuid4().hex[:8])
    agent_id, token = _agent_session(seed)
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    principal = ms._current_passthrough_caller()

    assert seed["exposed"] in _allowed_passthrough_names(principal)
    assert seed["exposed"] not in _allowed_passthrough_names(seed["caller_id"])
    with _upstream() as upstream:
        assert _forward(seed, principal) == "ok"
    assert upstream.await_args.kwargs["caller_user_id"] == seed["owner_id"]
    assert upstream.await_args.kwargs["caller_agent_id"] == agent_id


def test_agent_session_tools_list_filter_uses_the_principal(seeded_app, monkeypatch):
    from app.api.mcp.tools_generator import install_grant_filtered_list_tools, register_passthrough_tools

    seed = _seed(uuid.uuid4().hex[:8])
    _, token = _agent_session(seed)
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    mcp = MCPServer("t")
    names = register_passthrough_tools(mcp, caller_id_fn=ms._current_passthrough_caller)
    filtered = install_grant_filtered_list_tools(
        mcp,
        caller_id_fn=ms._current_caller_id,
        passthrough_names=names,
        caller_agent_fn=ms._current_caller_agent_id,
        passthrough_caller_fn=ms._current_passthrough_caller,
    )

    assert seed["exposed"] in {t.name for t in asyncio.run(filtered())}


def test_agent_session_outside_the_agents_connection_scope_stays_refused(seeded_app, monkeypatch):
    from app.api.mcp.tools_generator import _allowed_passthrough_names

    seed = _seed(uuid.uuid4().hex[:8])
    _, token = _agent_session(seed, connections_mode="selected")
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    principal = ms._current_passthrough_caller()

    assert seed["exposed"] not in _allowed_passthrough_names(principal)
    with _upstream() as upstream, pytest.raises(RuntimeError):
        _forward(seed, principal)
    upstream.assert_not_awaited()


def test_agent_session_of_a_deactivated_owner_resolves_no_caller(seeded_app, monkeypatch):
    seed = _seed(uuid.uuid4().hex[:8])
    _, token = _agent_session(seed)
    users_repo().update(seed["owner_id"], active=False)
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))

    assert ms._current_passthrough_caller() is None


def test_plain_session_token_resolves_to_the_user_id(monkeypatch):
    from app.auth.jwt import create_access_token

    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(create_access_token("analyst1", "a@test.com")))

    assert ms._current_passthrough_caller() == "analyst1"


def test_missing_token_resolves_no_caller(monkeypatch):
    monkeypatch.setattr(ms, "get_access_token", lambda: None)

    assert ms._current_passthrough_caller() is None


def test_a_disabled_source_is_not_listed_for_an_agent_session(seeded_app, monkeypatch):
    from app.api.mcp.tools_generator import _allowed_passthrough_names

    seed = _seed(uuid.uuid4().hex[:8])
    _, token = _agent_session(seed)
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    principal = ms._current_passthrough_caller()
    assert seed["exposed"] in _allowed_passthrough_names(principal)

    mcp_sources_repo().upsert(
        id=seed["source_id"],
        name=f"up-{seed['exposed']}",
        transport="stdio",
        command="/bin/true",
        args=[],
        enabled=False,
    )

    assert seed["exposed"] not in _allowed_passthrough_names(principal)


def test_agent_session_tool_calls_are_audited_under_the_agent_owner(seeded_app, monkeypatch):
    from app.api.mcp.tools_generator import install_tool_call_audit, register_passthrough_tools

    seed = _seed(uuid.uuid4().hex[:8])
    _, token = _agent_session(seed)
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    mcp = MCPServer("t")
    register_passthrough_tools(mcp, caller_id_fn=ms._current_passthrough_caller)
    audited = install_tool_call_audit(mcp, caller_id_fn=ms._current_passthrough_caller)

    with _upstream(), patch("src.audit_helpers.log_safe") as log_safe:
        asyncio.run(audited(seed["exposed"], {}))

    assert log_safe.call_args.kwargs["user_id"] == seed["owner_id"]
    assert log_safe.call_args.kwargs["result"] == "success"


def test_a_deactivated_account_loses_passthrough_tools_despite_a_live_token(seeded_app):
    from app.api.mcp.tools_generator import _allowed_passthrough_names

    seed = _seed(uuid.uuid4().hex[:8])
    assert seed["exposed"] in _allowed_passthrough_names(seed["owner_id"])

    users_repo().update(seed["owner_id"], active=False)

    assert seed["exposed"] not in _allowed_passthrough_names(seed["owner_id"])
    with _upstream() as upstream, pytest.raises(RuntimeError):
        _forward(seed, seed["owner_id"])
    upstream.assert_not_awaited()


def test_shared_agent_hides_and_refuses_sources_kept_to_the_owner(seeded_app, monkeypatch):
    import app.api.mcp_policy as policy
    from app.api.mcp.tools_generator import _allowed_passthrough_names, _forward_with_gates

    seed = _seed(uuid.uuid4().hex[:8])
    personal = _add_personal_login_tool(seed)
    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda agent_id: {personal["source_id"]: "owner_only"})
    _, token = _agent_session(seed)
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    principal = ms._current_passthrough_caller()

    listed = _allowed_passthrough_names(principal)
    assert personal["exposed"] not in listed
    assert seed["exposed"] in listed
    assert personal["exposed"] in _allowed_passthrough_names(seed["owner_id"])
    source = mcp_sources_repo().get(personal["source_id"])
    with _upstream() as upstream, pytest.raises(RuntimeError, match="not available to people the agent is shared with"):
        asyncio.run(
            _forward_with_gates(
                source=source, original_name="read", arguments={}, caller=principal, tool_id=personal["tool_id"]
            )
        )
    upstream.assert_not_awaited()


def test_owner_driving_their_own_narrowed_agent_keeps_personal_login_sources(seeded_app, monkeypatch):
    from app.api.mcp.tools_generator import _allowed_passthrough_names

    seed = _seed(uuid.uuid4().hex[:8])
    personal = _add_personal_login_tool(seed)
    _, token = _agent_session(seed, driver_email=seed["owner_email"])
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    principal = ms._current_passthrough_caller()

    assert principal.caller_user_id == seed["owner_id"]
    assert personal["exposed"] in _allowed_passthrough_names(principal)


def test_rest_passthrough_applies_the_same_personal_login_gate_to_a_shared_agent(seeded_app, monkeypatch):
    import app.api.mcp_policy as policy

    seed = _seed(uuid.uuid4().hex[:8])
    personal = _add_personal_login_tool(seed)
    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda agent_id: {personal["source_id"]: "owner_only"})
    _, token = _agent_session(seed)
    client = seeded_app["client"]
    hdr = {"Authorization": f"Bearer {token}"}

    listed = client.get("/api/mcp/passthrough/tools", headers=hdr)
    assert listed.status_code == 200, listed.text
    tool_ids = {t["tool_id"] for t in listed.json()}
    assert personal["tool_id"] not in tool_ids
    assert seed["tool_id"] in tool_ids
    forward = AsyncMock(side_effect=AssertionError("must not forward"))
    with patch("app.api.mcp_passthrough.call_tool_async", new=forward):
        refused = client.post(
            f"/api/mcp/passthrough/tools/{personal['tool_id']}/call", headers=hdr, json={"arguments": {}}
        )
    assert refused.status_code == 403, refused.text
    assert "not available to people the agent is shared with" in refused.text
    forward.assert_not_awaited()


def test_an_agent_principal_with_an_unknown_driver_counts_as_driven_by_a_non_owner():
    from app.api.mcp_policy import caller_authority
    from app.auth.session_principal import AgentPrincipal

    def principal(caller_user_id):
        return AgentPrincipal(
            session_id="s",
            agent_id="a",
            owner_user_id="owner",
            owner_email="owner@test.com",
            intersection={},
            caller_user_id=caller_user_id,
        )

    assert caller_authority(principal(None)).driven_by_non_owner is True
    assert caller_authority(principal("someone")).driven_by_non_owner is True
    assert caller_authority(principal("owner")).driven_by_non_owner is False


def test_personal_login_sources_are_per_user_or_oauth():
    from app.api.mcp_policy import uses_personal_login

    assert uses_personal_login({"scope": "per_user"})
    assert uses_personal_login({"scope": "per_user", "auth_method": "oauth"})
    assert uses_personal_login({"auth_method": "oauth"})
    assert not uses_personal_login({"scope": "shared", "auth_method": "bearer"})
    assert not uses_personal_login({})


def test_shared_agent_keeps_a_personal_login_source_it_holds_its_own_credential_for(seeded_app, monkeypatch):
    from app.api.mcp.tools_generator import _allowed_passthrough_names, _forward_with_gates

    seed = _seed(uuid.uuid4().hex[:8])
    personal = _add_personal_login_tool(seed)
    agent_id, token = _agent_session(seed)
    monkeypatch.setattr(
        "src.agent_credentials.agent_mcp_credential",
        lambda a, s: "agent-own-token" if (a, s) == (agent_id, personal["source_id"]) else None,
    )
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    principal = ms._current_passthrough_caller()

    assert personal["exposed"] in _allowed_passthrough_names(principal)
    source = mcp_sources_repo().get(personal["source_id"])
    with _upstream() as upstream:
        result = asyncio.run(
            _forward_with_gates(
                source=source, original_name="read", arguments={}, caller=principal, tool_id=personal["tool_id"]
            )
        )
    assert result == "ok"
    assert upstream.await_args.kwargs["caller_agent_id"] == agent_id

    client = seeded_app["client"]
    listed = client.get("/api/mcp/passthrough/tools", headers={"Authorization": f"Bearer {token}"})
    assert personal["tool_id"] in {t["tool_id"] for t in listed.json()}


def test_a_shared_agent_forward_never_falls_back_to_the_owners_personal_login(seeded_app, monkeypatch):
    from cryptography.fernet import Fernet

    from app.api.mcp.tools_generator import _forward_with_gates
    from connectors.mcp.client import ToolCallResult, resolve_source_credential
    from src.repositories import per_user_secrets_repo

    seed = _seed(uuid.uuid4().hex[:8])
    personal = _add_personal_login_tool(seed)
    agent_id, token = _agent_session(seed)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    per_user_secrets_repo().upsert(personal["source_id"], seed["owner_id"], "owner-personal-token")
    binding = {"value": "agent-own-token"}
    monkeypatch.setattr(
        "src.agent_credentials.agent_mcp_credential",
        lambda a, s: binding["value"] if (a, s) == (agent_id, personal["source_id"]) else None,
    )
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    principal = ms._current_passthrough_caller()
    resolved = {}

    async def _forward(source, name, arguments=None, *, caller_user_id=None, caller_agent_id=None, **_):
        resolved["held"] = resolve_source_credential(
            source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id
        )
        binding["value"] = None
        resolved["revoked"] = resolve_source_credential(
            source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id
        )
        return ToolCallResult(text="ok", data=None, is_error=False)

    source = mcp_sources_repo().get(personal["source_id"])
    with patch("app.api.mcp.tools_generator.call_tool_async", new=_forward):
        asyncio.run(
            _forward_with_gates(
                source=source, original_name="read", arguments={}, caller=principal, tool_id=personal["tool_id"]
            )
        )

    assert resolved["held"] == ("agent-own-token", "agent")
    assert resolved["revoked"] == (None, "none")


def test_a_personal_login_forward_with_an_unknown_driver_is_refused():
    from app.api.mcp_policy import CallerAuthority, OwnerLoginNotLent, forwarding_user_id

    unknown = CallerAuthority(user_id="owner", agent_id="a", restricted=True, driven_by_non_owner=True)
    colleague = CallerAuthority(
        user_id="owner", agent_id="a", restricted=True, driven_by_non_owner=True, driver_user_id="colleague"
    )
    owner = CallerAuthority(user_id="owner", agent_id="a", restricted=True)
    personal = {"id": "s", "scope": "per_user"}

    with pytest.raises(OwnerLoginNotLent):
        forwarding_user_id(unknown, personal)
    assert forwarding_user_id(colleague, personal) == "colleague"
    assert forwarding_user_id(owner, personal) == "owner"
    assert forwarding_user_id(colleague, {"id": "s", "scope": "shared"}) == "owner"
