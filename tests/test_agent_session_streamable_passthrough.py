from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from mcp.server.fastmcp import FastMCP

import app.api.mcp_streamable as ms
from app.chat.types import Surface
from src.db import get_system_db
from src.repositories import agents_repo, chat_session_repo
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository
from src.repositories.user_group_members import UserGroupMembersRepository
from src.repositories.user_groups import UserGroupsRepository
from src.repositories.users import UserRepository


class _Access:
    def __init__(self, token: str) -> None:
        self.token = token


def _seed(tag: str) -> dict:
    conn = get_system_db()
    users = UserRepository(conn)
    owner_id, owner_email = f"owner_{tag}", f"owner_{tag}@test.com"
    caller_id, caller_email = f"colleague_{tag}", f"colleague_{tag}@test.com"
    users.create(id=owner_id, email=owner_email, name="Owner")
    users.create(id=caller_id, email=caller_email, name="Colleague")
    group = UserGroupsRepository(conn).create(name=f"runners-{tag}", description="tool group")
    UserGroupMembersRepository(conn).add_member(owner_id, group["id"], source="admin")
    source_id = f"src_{tag}"
    MCPSourceRepository(conn).upsert(id=source_id, name=f"up-{tag}", transport="stdio", command="/bin/true", args=[])
    tool_id = f"up-{tag}.run"
    tools = ToolRegistryRepository(conn)
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="run",
        exposed_name=f"run_{tag}",
        mode=PASSTHROUGH,
        description="granted to the owner's group",
    )
    tools.add_grant(tool_id, group["id"])
    conn.close()
    return {
        "owner_id": owner_id,
        "caller_id": caller_id,
        "caller_email": caller_email,
        "source_id": source_id,
        "tool_id": tool_id,
        "exposed": f"run_{tag}",
    }


def _agent_session(seed: dict, *, connections_mode: str = "all") -> tuple[str, str]:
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
        user_email=seed["caller_email"], surface=Surface.WEB, agent_id=agent_id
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

    source = MCPSourceRepository(get_system_db()).get(seed["source_id"])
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
    mcp = FastMCP("t")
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
    conn = get_system_db()
    UserRepository(conn).update(seed["owner_id"], active=False)
    conn.close()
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

    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id=seed["source_id"],
        name=f"up-{seed['exposed']}",
        transport="stdio",
        command="/bin/true",
        args=[],
        enabled=False,
    )
    conn.close()

    assert seed["exposed"] not in _allowed_passthrough_names(principal)


def test_agent_session_tool_calls_are_audited_under_the_agent_owner(seeded_app, monkeypatch):
    from app.api.mcp.tools_generator import install_tool_call_audit, register_passthrough_tools

    seed = _seed(uuid.uuid4().hex[:8])
    _, token = _agent_session(seed)
    monkeypatch.setattr(ms, "get_access_token", lambda: _Access(token))
    mcp = FastMCP("t")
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

    conn = get_system_db()
    UserRepository(conn).update(seed["owner_id"], active=False)
    conn.close()

    assert seed["exposed"] not in _allowed_passthrough_names(seed["owner_id"])
    with _upstream() as upstream, pytest.raises(RuntimeError):
        _forward(seed, seed["owner_id"])
    upstream.assert_not_awaited()
