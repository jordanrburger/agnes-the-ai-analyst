"""An agent never inherits its owner's admin authority on passthrough gates.

Two shapes forward on an agent's behalf WITHOUT an ``AgentPrincipal``:

- the kai engine's ``/api/kai/mcp`` bridge → Streamable transport, which
  resolves a bare owner id plus ``caller_agent_id``
  (``app/api/mcp/tools_generator``);
- a passthrough agent (every ``*_mode='all'``) whose broker-minted identity is
  the plain owner JWT carrying a ``chat_session_id`` claim → REST
  ``/api/mcp/passthrough``.

Both used to gate on the owner's bare id, so an admin-owned agent took the
admin short-circuit and reached every tool regardless of ``tool_grants``. Once
an agent is resolved for the call, the gate runs with a restricted authority
(``is_admin=False``) — the owner's own interactive call keeps the admin path.
"""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from app.chat.types import Surface
from src.db import SYSTEM_ADMIN_GROUP, get_system_db
from src.repositories import agents_repo, chat_session_repo
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository
from src.repositories.user_group_members import UserGroupMembersRepository
from src.repositories.user_groups import UserGroupsRepository
from src.repositories.users import UserRepository


def _seed(tag: str) -> tuple[str, str, str]:
    """An admin owner, and one passthrough tool granted ONLY to a group the
    owner is not in. Returns (owner_id, owner_email, tool_id)."""
    conn = get_system_db()
    owner_id, email = f"adm_owner_{tag}", f"adm_owner_{tag}@test.com"
    UserRepository(conn).create(id=owner_id, email=email, name="Admin Owner")
    admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
    UserGroupMembersRepository(conn).add_member(owner_id, admin_gid, source="system_seed")
    src_id = f"src_{tag}"
    MCPSourceRepository(conn).upsert(id=src_id, name=f"up-{tag}", transport="stdio", command="/bin/true", args=[])
    tool_id = f"up-{tag}.ping"
    tools = ToolRegistryRepository(conn)
    tools.upsert(
        tool_id=tool_id,
        source_id=src_id,
        original_name="ping",
        exposed_name=f"ping_{tag}",
        mode=PASSTHROUGH,
        description="granted to a group the owner is not in",
    )
    other = UserGroupsRepository(conn).create(name=f"other-{tag}", description="not the owner's")
    tools.add_grant(tool_id, other["id"])
    conn.close()
    return owner_id, email, tool_id


def _passthrough_agent_session(owner_id: str, owner_email: str) -> tuple[str, str]:
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner_id,
        name="Passthrough Agent",
        slug=f"pt-agent-{uuid.uuid4().hex[:8]}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    session = chat_session_repo().create_session(user_email=owner_email, surface=Surface.WEB, agent_id=agent_id)
    return agent_id, session.id


def _upstream(target: str):
    from connectors.mcp.client import ToolCallResult

    return patch(target, new=AsyncMock(return_value=ToolCallResult(text="ok", data=None, is_error=False)))


def test_rest_passthrough_agent_of_an_admin_is_gated_on_grants(seeded_app):
    from app.auth.access import mint_session_jwt
    from app.auth.jwt import create_access_token

    tag = uuid.uuid4().hex[:8]
    owner_id, email, tool_id = _seed(tag)
    _, session_id = _passthrough_agent_session(owner_id, email)
    client = seeded_app["client"]

    agent_token = mint_session_jwt(email, session_id)
    hdr = {"Authorization": f"Bearer {agent_token}"}
    listed = client.get("/api/mcp/passthrough/tools", headers=hdr)
    assert listed.status_code == 200, listed.text
    assert tool_id not in {t["tool_id"] for t in listed.json()}
    with _upstream("app.api.mcp_passthrough.call_tool_async") as forward:
        r = client.post(f"/api/mcp/passthrough/tools/{tool_id}/call", headers=hdr, json={"arguments": {}})
    assert r.status_code == 403, r.text
    forward.assert_not_awaited()

    # The owner's own interactive call keeps the admin short-circuit.
    own = {"Authorization": f"Bearer {create_access_token(owner_id, email)}"}
    assert tool_id in {t["tool_id"] for t in client.get("/api/mcp/passthrough/tools", headers=own).json()}
    with _upstream("app.api.mcp_passthrough.call_tool_async"):
        ok = client.post(f"/api/mcp/passthrough/tools/{tool_id}/call", headers=own, json={"arguments": {}})
    assert ok.status_code == 200, ok.text


def test_source_detail_for_a_passthrough_agent_of_an_admin_is_gated_on_grants(seeded_app):
    from app.auth.access import mint_session_jwt
    from app.auth.jwt import create_access_token

    tag = uuid.uuid4().hex[:8]
    owner_id, email, _ = _seed(tag)
    _, session_id = _passthrough_agent_session(owner_id, email)
    client = seeded_app["client"]
    path = f"/api/mcp/passthrough/sources/src_{tag}"

    agent = client.get(path, headers={"Authorization": f"Bearer {mint_session_jwt(email, session_id)}"})
    assert agent.status_code == 404, agent.text
    assert agent.json()["detail"] == "connection_not_found"

    own = client.get(path, headers={"Authorization": f"Bearer {create_access_token(owner_id, email)}"})
    assert own.status_code == 200, own.text
    assert {t["name"] for t in own.json()["tools"]} == {f"ping_{tag}"}


def test_kai_transport_agent_of_an_admin_is_gated_on_grants(seeded_app):
    from app.api.mcp.tools_generator import _allowed_passthrough_names, _forward_with_gates

    tag = uuid.uuid4().hex[:8]
    owner_id, email, tool_id = _seed(tag)
    agent_id, _ = _passthrough_agent_session(owner_id, email)
    source = MCPSourceRepository(get_system_db()).get(f"src_{tag}")

    def _call(agent):
        return asyncio.run(
            _forward_with_gates(
                source=source,
                original_name="ping",
                arguments={},
                caller=owner_id,
                tool_id=tool_id,
                caller_agent_id=agent,
            )
        )

    with _upstream("app.api.mcp.tools_generator.call_tool_async") as forward:
        with pytest.raises(RuntimeError):
            _call(agent_id)
    forward.assert_not_awaited()
    assert f"ping_{tag}" not in _allowed_passthrough_names(owner_id, agent_id)

    # No agent resolved → the owner's own admin authority, unchanged.
    with _upstream("app.api.mcp.tools_generator.call_tool_async"):
        assert _call(None).content[0].text == "ok"
    assert f"ping_{tag}" in _allowed_passthrough_names(owner_id)


def test_the_owners_default_agent_is_the_owners_own_web_chat(seeded_app):
    """Every web chat session is attributed to the owner's default agent
    (``app/api/chat._default_agent_id``) with "behavior otherwise unchanged",
    so an admin's own web chat keeps the admin short-circuit; only a NAMED
    agent is restricted."""
    from app.api.mcp_policy import agent_call_authority
    from app.auth.access import mint_session_jwt

    tag = uuid.uuid4().hex[:8]
    owner_id, email, tool_id = _seed(tag)
    default_id = agents_repo().get_or_create_default(owner_id)["id"]
    assert agent_call_authority(owner_id, default_id).is_admin is True
    session = chat_session_repo().create_session(user_email=email, surface=Surface.WEB, agent_id=default_id)
    hdr = {"Authorization": f"Bearer {mint_session_jwt(email, session.id)}"}
    with _upstream("app.api.mcp_passthrough.call_tool_async"):
        r = seeded_app["client"].post(f"/api/mcp/passthrough/tools/{tool_id}/call", headers=hdr, json={"arguments": {}})
    assert r.status_code == 200, r.text


def test_an_unresolvable_agent_fails_closed(monkeypatch):
    from app.api import mcp_policy

    def _boom():
        raise RuntimeError("db down")

    monkeypatch.setattr("src.repositories.agents_repo", _boom)
    monkeypatch.setattr(
        mcp_policy, "caller_authority", lambda c: mcp_policy.CallerAuthority(user_id="u", is_admin=True)
    )
    a = mcp_policy.agent_call_authority("u", "ag")
    assert a.is_admin is False and a.restricted is True


def test_caller_authority_passes_an_authority_through():
    from app.api.mcp_policy import CallerAuthority, agent_call_authority, caller_authority

    a = CallerAuthority(user_id="u", is_admin=False, agent_id="ag", restricted=True)
    assert caller_authority(a) is a
    assert agent_call_authority("u", None).agent_id is None
    restricted = agent_call_authority({"id": "u"}, "ag")
    assert restricted == CallerAuthority(user_id="u", is_admin=False, agent_id="ag", restricted=True)
