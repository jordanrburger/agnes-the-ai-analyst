from __future__ import annotations

import uuid

from app.auth.pat_resolver import resolve_token_to_user
from app.auth.session_principal import AgentPrincipal, ChannelAnswerPrincipal
from app.chat.types import Surface
from src.db import get_system_db
from src.repositories import (
    agents_repo,
    chat_session_repo,
    resource_grants_repo,
    table_registry_repo,
    user_group_members_repo,
    user_groups_repo,
)
from src.repositories.users import UserRepository


def _setup():
    tag = uuid.uuid4().hex[:8]
    user_id = f"chan_user_{tag}"
    email = f"chan_{tag}@test.com"
    conn = get_system_db()
    UserRepository(conn).create(id=user_id, email=email, name="Channel Reach")
    conn.close()
    own_group = user_groups_repo().create(name=f"chan-own-{tag}")
    user_group_members_repo().add_member(user_id, own_group["id"], "admin")
    everyone = user_groups_repo().get_by_name("Everyone")
    user_group_members_repo().add_member(user_id, everyone["id"], "admin")
    tables = {"open": f"chan_open_{tag}", "mine": f"chan_mine_{tag}", "policy": f"chan_policy_{tag}"}
    registry = table_registry_repo()
    for rid in tables.values():
        registry.register(id=rid, name=rid, source_type="keboola")
    registry.set_access_policy(tables["policy"], sql="SELECT 1", note=None, updated_by="admin")
    grants = resource_grants_repo()
    grants.create(everyone["id"], "table", tables["open"])
    grants.create(everyone["id"], "table", tables["policy"])
    grants.create(own_group["id"], "table", tables["mine"])
    grants.create(own_group["id"], "table", tables["open"])
    grants.create(own_group["id"], "table", tables["policy"])
    return user_id, email, tables


def _token_for(email, session_id, channel=False):
    from app.auth.access import mint_session_jwt

    return mint_session_jwt(email, session_id, channel=channel)


def _session(email, surface, origin, agent_id=None):
    return chat_session_repo().create_session(user_email=email, surface=surface, agent_id=agent_id).id


def test_channel_session_reads_only_what_everyone_reads(e2e_env):
    user_id, email, tables = _setup()
    session_id = _session(email, Surface.SLACK_THREAD, "slack_thread")
    principal, reason = resolve_token_to_user(None, _token_for(email, session_id))
    assert reason is None
    assert isinstance(principal, ChannelAnswerPrincipal)
    assert principal.intersection.get("table", frozenset()) & set(tables.values()) == {tables["open"]}


def test_direct_message_session_keeps_full_reach(e2e_env):
    user_id, email, tables = _setup()
    session_id = _session(email, Surface.SLACK_DM, "slack_dm")
    principal, reason = resolve_token_to_user(None, _token_for(email, session_id))
    assert reason is None
    assert isinstance(principal, dict) and principal["id"] == user_id


def test_bound_channel_session_is_narrowed_too(e2e_env):
    user_id, email, tables = _setup()
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=user_id,
        name="Channel Agent",
        slug=f"chan-agent-{agent_id[:8]}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    session_id = _session(email, Surface.SLACK_THREAD, "slack_routed", agent_id=agent_id)
    principal, reason = resolve_token_to_user(None, _token_for(email, session_id))
    assert reason is None
    assert isinstance(principal, AgentPrincipal)
    assert principal.intersection.get("table", frozenset()) & set(tables.values()) == {tables["open"]}


def test_agent_session_token_in_a_channel_is_narrowed(e2e_env):
    from app.auth.access import mint_agent_session_jwt

    user_id, email, tables = _setup()
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=user_id,
        name="Channel Agent",
        slug=f"chan-agent-{agent_id[:8]}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="selected",
        memory_mode="all",
    )
    session_id = _session(email, Surface.SLACK_THREAD, "slack_routed", agent_id=agent_id)
    principal, reason = resolve_token_to_user(None, mint_agent_session_jwt(session_id))
    assert reason is None
    assert isinstance(principal, AgentPrincipal)
    assert not set(tables.values()) & principal.intersection.get("table", frozenset())
    assert principal.channel_answer is True
    from app.auth.human_caller import resolve_human_caller

    assert resolve_human_caller(principal) is None


def test_channel_session_gets_the_rule_in_its_instructions_not_its_message(e2e_env, tmp_path):
    from app.chat.session_context import materialize_session_context
    from src.source_access.channel_reach import CHANNEL_DATA_HINT, CHANNEL_RULES_FILE

    user_id, email, tables = _setup()
    channel = chat_session_repo().get_session(_session(email, Surface.SLACK_THREAD, "slack_thread"))
    direct = chat_session_repo().get_session(_session(email, Surface.SLACK_DM, "slack_dm"))
    channel_dir, direct_dir = tmp_path / "channel", tmp_path / "direct"
    for session, path in ((channel, channel_dir), (direct, direct_dir)):
        path.mkdir()
        materialize_session_context(session, path)
    assert CHANNEL_DATA_HINT in (channel_dir / ".claude" / "rules" / CHANNEL_RULES_FILE).read_text()
    assert not (direct_dir / ".claude" / "rules" / CHANNEL_RULES_FILE).exists()


def test_mcp_transport_resolves_an_unbound_channel_session_to_the_narrowed_principal(e2e_env, monkeypatch):
    import types

    from app.api import mcp_streamable
    from app.api.mcp_policy import caller_authority

    user_id, email, tables = _setup()
    session_id = _session(email, Surface.SLACK_THREAD, "slack_thread")
    token = _token_for(email, session_id)
    monkeypatch.setattr(mcp_streamable, "get_access_token", lambda: types.SimpleNamespace(token=token))
    caller = mcp_streamable._current_passthrough_caller()
    assert isinstance(caller, ChannelAnswerPrincipal)
    assert caller_authority(caller).user_id is None


def test_token_of_a_vanished_channel_session_fails_closed(e2e_env):
    user_id, email, tables = _setup()
    token = _token_for(email, uuid.uuid4().hex, channel=True)
    principal, reason = resolve_token_to_user(None, token)
    assert principal is None and reason == "invalid_token"


def test_channel_refusal_of_a_table_carries_the_hint_and_personal_logins_are_not_forwarded(e2e_env):
    from app.api.mcp_policy import CallerAuthority, sign_in_plan
    from src.rbac import table_denial
    from src.source_access.channel_reach import CHANNEL_DATA_HINT

    user_id, email, tables = _setup()
    session_id = _session(email, Surface.SLACK_THREAD, "slack_thread")
    principal, _ = resolve_token_to_user(None, _token_for(email, session_id))
    assert table_denial(tables["mine"], principal).message == CHANNEL_DATA_HINT
    authority = CallerAuthority(user_id=user_id, restricted=True, channel_answer=True)
    assert sign_in_plan({"id": "s", "scope": "per_user"}, authority) == (None, False)
    assert sign_in_plan({"id": "s", "scope": "shared"}, authority) == (user_id, False)
