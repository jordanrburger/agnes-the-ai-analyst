from __future__ import annotations

import asyncio
import uuid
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


def _user(tag: str, role: str) -> dict:
    uid = f"{role}_{tag}"
    users_repo().create(id=uid, email=f"{uid}@test.com", name=role)
    return {"id": uid, "email": f"{uid}@test.com"}


def _group(tag: str, name: str, *members: dict) -> str:
    group = user_groups_repo().create(name=f"{name}-{tag}", description=name)
    for m in members:
        user_group_members_repo().add_member(m["id"], group["id"], source="admin")
    return group["id"]


def _personal_source(tag: str, *, mutating: bool = False, scope: str = "per_user") -> dict:
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id,
        name=f"Tracker {tag}",
        transport="http",
        url=f"https://{tag}.example.com/mcp",
        auth_method="bearer",
        scope=scope,
    )
    tool_id = f"{source_id}.run"
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="run",
        exposed_name=f"run_{tag}",
        mode=PASSTHROUGH,
        description="a personal-login tool",
        mutating=mutating,
    )
    return {"source_id": source_id, "tool_id": tool_id, "exposed": f"run_{tag}"}


def _agent(owner: dict) -> str:
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner["id"],
        name="Agent",
        slug=f"agent-{uuid.uuid4().hex[:8]}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    return agent_id


def _principal(agent_id: str, driver: dict):
    from app.auth.access import mint_agent_session_jwt
    from app.auth.pat_resolver import resolve_token_to_user

    session = chat_session_repo().create_session(user_email=driver["email"], surface=Surface.API, agent_id=agent_id)
    principal, _ = resolve_token_to_user(None, mint_agent_session_jwt(session.id))
    return principal


def _modes(monkeypatch, by_agent: dict[str, dict[str, str]]) -> None:
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda agent_id: dict(by_agent.get(agent_id, {})))


def _listed(principal) -> set[str]:
    from app.api.mcp.tools_generator import _allowed_passthrough_names
    from app.api.mcp_passthrough import _visible_passthrough_tools

    streamable = _allowed_passthrough_names(principal)
    assert streamable == {t["exposed_name"] for t in _visible_passthrough_tools(principal)}
    return streamable


def _forward(source: dict, principal):
    from app.api.mcp.tools_generator import _forward_with_gates
    from connectors.mcp.client import ToolCallResult

    upstream = AsyncMock(return_value=ToolCallResult(text="ok", data=None, is_error=False))
    with patch("app.api.mcp.tools_generator.call_tool_async", new=upstream):
        asyncio.run(
            _forward_with_gates(
                source=mcp_sources_repo().get(source["source_id"]),
                original_name="run",
                arguments={},
                caller=principal,
                tool_id=source["tool_id"],
            )
        )
    return upstream.await_args.kwargs["caller_user_id"]


@pytest.fixture
def delegation():
    tag = uuid.uuid4().hex[:8]
    owner_a, owner_b, caller = _user(tag, "ownerA"), _user(tag, "ownerB"), _user(tag, "caller")
    linear = _personal_source(tag)
    group = _group(tag, "everyone-like", owner_a, owner_b, caller)
    tool_registry_repo().add_grant(linear["tool_id"], group)
    for person in (owner_a, owner_b, caller):
        per_user_secrets_repo().upsert(linear["source_id"], person["id"], f"token-of-{person['id']}")
    agent_a, agent_b = _agent(owner_a), _agent(owner_b)
    return {
        "owner_a": owner_a,
        "owner_b": owner_b,
        "caller": caller,
        "linear": linear,
        "agent_a": agent_a,
        "agent_b": agent_b,
        "child": lambda: _principal(agent_b, caller),
    }


@pytest.mark.parametrize(
    ("b_mode", "expected"),
    [("each_person", "caller"), ("owner", "owner_b"), ("owner_only", None)],
)
def test_a_delegated_child_follows_the_target_agents_mode_and_never_agent_as_owner(
    seeded_app, monkeypatch, delegation, b_mode, expected
):
    d = delegation
    _modes(
        monkeypatch,
        {d["agent_a"]: {d["linear"]["source_id"]: "owner"}, d["agent_b"]: {d["linear"]["source_id"]: b_mode}},
    )
    child = d["child"]()

    assert child.caller_user_id == d["caller"]["id"]
    assert child.owner_user_id == d["owner_b"]["id"]
    if expected is None:
        assert d["linear"]["exposed"] not in _listed(child)
        with pytest.raises(RuntimeError, match="personal login"):
            _forward(d["linear"], child)
        return
    assert d["linear"]["exposed"] in _listed(child)
    signed_in_as = _forward(d["linear"], child)
    assert signed_in_as == d[expected]["id"]
    assert signed_in_as != d["owner_a"]["id"]


@pytest.mark.parametrize("scope", ["per_user", "shared"])
def test_a_colleague_still_needs_their_own_right_to_write(seeded_app, monkeypatch, scope):
    tag = uuid.uuid4().hex[:8]
    owner, colleague = _user(tag, "owner"), _user(tag, "colleague")
    writer = _personal_source(tag, mutating=True, scope=scope)
    tool_registry_repo().add_grant(writer["tool_id"], _group(tag, "owners", owner), allow_mutating=True)
    tool_registry_repo().add_grant(writer["tool_id"], _group(tag, "readers", colleague), allow_mutating=False)
    for person in (owner, colleague):
        per_user_secrets_repo().upsert(writer["source_id"], person["id"], f"token-of-{person['id']}")
    agent_id = _agent(owner)

    with pytest.raises(RuntimeError, match="mutating"):
        _forward(writer, _principal(agent_id, colleague))
    assert _forward(writer, _principal(agent_id, owner)) == owner["id"]


@pytest.mark.parametrize("connection", ["shared", "owners_account", "agent_credential"])
def test_a_colleague_reaches_a_connection_tool_only_when_their_own_groups_hold_it(seeded_app, monkeypatch, connection):
    tag = uuid.uuid4().hex[:8]
    owner, colleague = _user(tag, "owner"), _user(tag, "colleague")
    tool = _personal_source(tag, scope="shared" if connection == "shared" else "per_user")
    tool_registry_repo().add_grant(tool["tool_id"], _group(tag, "owners", owner))
    per_user_secrets_repo().upsert(tool["source_id"], owner["id"], "owner-token")
    agent_id = _agent(owner)
    if connection == "owners_account":
        _modes(monkeypatch, {agent_id: {tool["source_id"]: "owner"}})
    if connection == "agent_credential":
        monkeypatch.setattr("src.agent_credentials.agent_mcp_credential", lambda agent, source: "agent-token")

    colleague_session = _principal(agent_id, colleague)
    assert tool["exposed"] not in _listed(colleague_session)
    with pytest.raises(RuntimeError, match="no grant"):
        _forward(tool, colleague_session)

    owner_session = _principal(agent_id, owner)
    assert tool["exposed"] in _listed(owner_session)
    assert _forward(tool, owner_session) == owner["id"]

    tool_registry_repo().add_grant(tool["tool_id"], _group(tag, "colleagues", colleague))
    assert tool["exposed"] in _listed(colleague_session)
    _forward(tool, colleague_session)


def test_their_own_account_respects_a_source_kept_from_their_groups(seeded_app, monkeypatch):
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo

    tag = uuid.uuid4().hex[:8]
    owner, colleague = _user(tag, "owner"), _user(tag, "colleague")
    linear = _personal_source(tag)
    owners, everyone = _group(tag, "owners", owner), _group(tag, "all", owner, colleague)
    tool_registry_repo().add_grant(linear["tool_id"], everyone)
    resource_grants_repo().create(
        group_id=owners, resource_type=ResourceType.MCP_SOURCE, resource_id=linear["source_id"]
    )
    per_user_secrets_repo().upsert(linear["source_id"], colleague["id"], "colleague-token")
    principal = _principal(_agent(owner), colleague)

    assert linear["exposed"] not in _listed(principal)
    with pytest.raises(RuntimeError):
        _forward(linear, principal)


def test_an_agents_own_token_is_used_for_everyone_whatever_the_mode(seeded_app, monkeypatch):
    tag = uuid.uuid4().hex[:8]
    owner, colleague = _user(tag, "owner"), _user(tag, "colleague")
    linear = _personal_source(tag)
    tool_registry_repo().add_grant(linear["tool_id"], _group(tag, "users", owner, colleague))
    agent_id = _agent(owner)
    monkeypatch.setattr("src.agent_credentials.agent_mcp_credential", lambda agent, source: "agent-token")

    from app.api.mcp.tools_generator import _forward_with_gates
    from connectors.mcp.client import ToolCallResult, resolve_source_credential

    forwarded_as = {"each_person": colleague["id"], "owner": owner["id"], "owner_only": colleague["id"]}
    for mode, expected_user in forwarded_as.items():
        _modes(monkeypatch, {agent_id: {linear["source_id"]: mode}})
        principal = _principal(agent_id, colleague)
        assert linear["exposed"] in _listed(principal)
        seen = {}

        async def _upstream(source, name, arguments=None, *, caller_user_id=None, caller_agent_id=None, **_):
            seen["user"] = caller_user_id
            seen["credential"] = resolve_source_credential(
                source, caller_user_id=caller_user_id, caller_agent_id=caller_agent_id
            )
            return ToolCallResult(text="ok", data=None, is_error=False)

        with patch("app.api.mcp.tools_generator.call_tool_async", new=_upstream):
            asyncio.run(
                _forward_with_gates(
                    source=mcp_sources_repo().get(linear["source_id"]),
                    original_name="run",
                    arguments={},
                    caller=principal,
                    tool_id=linear["tool_id"],
                )
            )
        assert seen["user"] == expected_user, mode
        assert seen["credential"] == ("agent-token", "agent"), mode


def test_an_agent_pat_cannot_reach_passthrough_tools(seeded_app):
    from app.auth.jwt import create_access_token

    tag = uuid.uuid4().hex[:8]
    owner = _user(tag, "owner")
    token = create_access_token(owner["id"], owner["email"], typ="agent_pat", extra_claims={"agent_id": _agent(owner)})
    resp = seeded_app["client"].get("/api/mcp/passthrough/tools", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401, resp.text


def test_the_audit_row_names_who_drove_the_call_and_whose_account_signed_in(seeded_app, delegation):
    import json
    from types import SimpleNamespace

    from app.api.mcp_passthrough import InvokeRequest, invoke_passthrough_tool
    from connectors.mcp.client import ToolCallResult
    from src.repositories import audit_repo

    d = delegation
    upstream = AsyncMock(return_value=ToolCallResult(text="ok", data=None, is_error=False))
    with patch("app.api.mcp_passthrough.call_tool_async", new=upstream):
        asyncio.run(
            invoke_passthrough_tool(
                d["linear"]["tool_id"],
                InvokeRequest(arguments={}),
                SimpleNamespace(state=SimpleNamespace()),
                d["child"](),
            )
        )

    rows, _ = audit_repo().query(action="mcp.passthrough_call", limit=5)
    params = rows[0]["params"]
    params = json.loads(params) if isinstance(params, str) else params
    assert rows[0]["user_id"] == d["owner_b"]["id"]
    assert params["signed_in_as"] == d["caller"]["id"]
    assert params["driven_by"] == d["caller"]["id"]


def test_each_person_driving_a_shared_agent_spends_their_own_rate_limit(seeded_app):
    from app.api.mcp_policy import reset_rate_buckets_for_tests

    reset_rate_buckets_for_tests()
    tag = uuid.uuid4().hex[:8]
    owner, first, second = _user(tag, "owner"), _user(tag, "first"), _user(tag, "second")
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(id=source_id, name=f"Runner {tag}", transport="stdio", command="/bin/true", args=[])
    tool_id = f"{source_id}.run"
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="run",
        exposed_name=f"run_{tag}",
        mode=PASSTHROUGH,
        description="one call a minute",
        rate_limit_pm=1,
    )
    tool_registry_repo().add_grant(tool_id, _group(tag, "runners", owner, first, second))
    runner = {"source_id": source_id, "tool_id": tool_id}
    agent_id = _agent(owner)

    _forward(runner, _principal(agent_id, first))
    _forward(runner, _principal(agent_id, second))
    _forward(runner, _principal(agent_id, owner))
    with pytest.raises(RuntimeError, match="[Rr]ate"):
        _forward(runner, _principal(agent_id, first))
    reset_rate_buckets_for_tests()


def test_an_unreadable_mode_keeps_personal_logins_to_the_owner(seeded_app, monkeypatch, delegation):
    import src.repositories as repos

    d = delegation

    class _Broken:
        def modes_for_agent(self, agent_id):
            raise RuntimeError("database went away")

    monkeypatch.setattr(repos, "agent_connection_sign_ins_repo", lambda: _Broken())
    child = d["child"]()

    assert d["linear"]["exposed"] not in _listed(child)
    with pytest.raises(RuntimeError, match="personal login"):
        _forward(d["linear"], child)


def test_an_unreadable_agent_token_refuses_cleanly(seeded_app, monkeypatch, delegation):
    from src.agent_credentials import AgentCredentialUnavailable

    d = delegation

    def _unreadable(agent_id, source_id):
        raise AgentCredentialUnavailable(agent_id, source_id)

    monkeypatch.setattr("src.agent_credentials.agent_mcp_credential", _unreadable)
    child = d["child"]()

    assert d["linear"]["exposed"] not in _listed(child)
    with pytest.raises(RuntimeError, match="Could not check how"):
        _forward(d["linear"], child)


def test_an_agent_token_call_is_not_audited_as_the_drivers_sign_in(seeded_app, monkeypatch, delegation):
    import json
    from types import SimpleNamespace

    from app.api.mcp_passthrough import InvokeRequest, invoke_passthrough_tool
    from connectors.mcp.client import ToolCallResult
    from src.repositories import audit_repo

    d = delegation
    monkeypatch.setattr("src.agent_credentials.agent_mcp_credential", lambda agent, source: "agent-token")
    upstream = AsyncMock(return_value=ToolCallResult(text="ok", data=None, is_error=False))
    with patch("app.api.mcp_passthrough.call_tool_async", new=upstream):
        asyncio.run(
            invoke_passthrough_tool(
                d["linear"]["tool_id"],
                InvokeRequest(arguments={}),
                SimpleNamespace(state=SimpleNamespace()),
                d["child"](),
            )
        )

    rows, _ = audit_repo().query(action="mcp.passthrough_call", limit=5)
    params = rows[0]["params"]
    params = json.loads(params) if isinstance(params, str) else params
    assert params["credential"] == "agent"
    assert "signed_in_as" not in params
    assert params["driven_by"] == d["caller"]["id"]
