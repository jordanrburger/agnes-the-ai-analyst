from __future__ import annotations

import uuid

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from mcp.server.mcpserver.exceptions import ToolError

from app.api.mcp.tools_generator import PassthroughRefusal, _authorize_call
from app.api.mcp_policy import (
    CallerAuthority,
    RateLimited,
    SourceUrlRefused,
    enforce_passthrough_access,
    passthrough_access_verdict,
    passthrough_forward_verdict,
)
from src.repositories import (
    agents_repo,
    mcp_sources_repo,
    tool_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.tool_registry import PASSTHROUGH

SCHEMA = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}


def _seed(*, granted: bool = True, mutating: bool = False, allow_mutating: bool = False, source_enabled: bool = True):
    tag = uuid.uuid4().hex[:8]
    user_id = f"verdict_{tag}"
    users_repo().create(id=user_id, email=f"{user_id}@test.com", name="Caller")
    group = user_groups_repo().create(name=f"verdict-{tag}", description="g")
    user_group_members_repo().add_member(user_id, group["id"], source="admin")
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id, name=f"Source {tag}", transport="stdio", command="/bin/true", args=[], enabled=source_enabled
    )
    tool_id = f"{source_id}.search"
    tools = tool_registry_repo()
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="search",
        exposed_name=f"search_{tag}",
        mode=PASSTHROUGH,
        input_schema=SCHEMA,
        mutating=mutating,
    )
    if granted:
        tools.add_grant(tool_id, group["id"], allow_mutating=True if allow_mutating else None)
    return {
        "user_id": user_id,
        "tool": tools.get(tool_id),
        "source": mcp_sources_repo().get(source_id),
        "authority": CallerAuthority(user_id=user_id),
    }


def test_an_ungranted_tool_is_refused_with_no_grant(seeded_app):
    seed = _seed(granted=False)
    refusal = passthrough_access_verdict(seed["tool"], seed["authority"])
    assert refusal is not None and refusal.code == "no_grant"


def test_a_mutating_tool_without_the_opt_in_is_refused_unless_mutating_is_left_out(seeded_app):
    seed = _seed(mutating=True)
    assert passthrough_access_verdict(seed["tool"], seed["authority"]).code == "mutating_not_allowed"
    assert passthrough_access_verdict(seed["tool"], seed["authority"], include_mutating=False) is None


def test_a_connection_outside_the_agents_scope_is_refused(seeded_app):
    seed = _seed()
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=seed["user_id"],
        name="Scoped",
        slug=f"scoped-{uuid.uuid4().hex[:6]}",
        connections_mode="selected",
    )
    authority = CallerAuthority(user_id=seed["user_id"], agent_id=agent_id, restricted=True)
    assert passthrough_access_verdict(seed["tool"], authority).code == "not_in_scope"


def test_the_forward_verdict_names_a_missing_or_disabled_connection(seeded_app):
    seed = _seed()
    assert passthrough_forward_verdict(seed["tool"], None, seed["authority"], None).code == "source_missing"
    off = _seed(source_enabled=False)
    assert passthrough_forward_verdict(off["tool"], off["source"], off["authority"], None).code == "source_disabled"


def test_the_forward_verdict_passes_a_healthy_shared_connection(seeded_app):
    seed = _seed()
    assert passthrough_forward_verdict(seed["tool"], seed["source"], seed["authority"], None) is None


def test_the_forward_verdict_maps_a_url_refusal_to_its_code(seeded_app, monkeypatch):
    seed = _seed()

    def refuse(source):
        raise SourceUrlRefused(source, "address_in_blocked_range: 10.0.0.1")

    monkeypatch.setattr("app.api.mcp_policy.enforce_source_url_runtime_policy", refuse)
    refusal = passthrough_forward_verdict(seed["tool"], seed["source"], seed["authority"], None)
    assert refusal.code == "source_url_refused"


def test_the_verdicts_consume_no_rate_limit_allowance(seeded_app, monkeypatch):
    seed = _seed()
    calls = []
    monkeypatch.setattr("app.api.mcp_policy.check_rate_limit", lambda *a, **k: calls.append(a))
    assert passthrough_access_verdict(seed["tool"], seed["authority"]) is None
    assert passthrough_forward_verdict(seed["tool"], seed["source"], seed["authority"], None) is None
    assert calls == []


def test_an_admitted_call_still_consumes_exactly_one_token_charged_to_the_driver(seeded_app, monkeypatch):
    seed = _seed()
    calls = []
    monkeypatch.setattr("app.api.mcp_policy.check_rate_limit", lambda *a, **k: calls.append(a))
    enforce_passthrough_access(seed["tool"], seed["authority"])
    assert [(c[0], c[1]) for c in calls] == [(seed["tool"]["tool_id"], seed["user_id"])]


def test_an_exhausted_caller_is_still_rate_limited(seeded_app, monkeypatch):
    seed = _seed()

    def exhausted(*_a, **_k):
        raise RateLimited(3)

    monkeypatch.setattr("app.api.mcp_policy.check_rate_limit", exhausted)
    with pytest.raises(RateLimited):
        enforce_passthrough_access(seed["tool"], seed["authority"])


def _call(seed: dict, arguments: dict):
    return _authorize_call(
        source=seed["source"],
        original_name="search",
        arguments=arguments,
        caller=seed["user_id"],
        tool_id=seed["tool"]["tool_id"],
        caller_agent_id=None,
        row=seed["tool"],
        headers=None,
    )


def test_an_argument_error_is_reported_before_the_source_gates_and_is_not_charged(seeded_app, monkeypatch):
    seed = _seed(source_enabled=False)
    charged = []
    monkeypatch.setattr("app.api.mcp_policy.check_rate_limit", lambda *a, **k: charged.append(a))
    with pytest.raises(ToolError, match="missing required"):
        _call(seed, {})
    assert charged == []


def test_valid_arguments_reach_the_source_gate_after_one_charge(seeded_app, monkeypatch):
    seed = _seed(source_enabled=False)
    charged = []
    monkeypatch.setattr("app.api.mcp_policy.check_rate_limit", lambda *a, **k: charged.append(a))
    with pytest.raises(PassthroughRefusal):
        _call(seed, {"q": "x"})
    assert len(charged) == 1
