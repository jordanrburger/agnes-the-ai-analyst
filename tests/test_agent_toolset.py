from __future__ import annotations

import json
import uuid

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.agent_tool_preflight import resolve_agent_toolset
from src.repositories import (
    agents_repo,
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


def _seed(
    *,
    scope: str = "shared",
    mutating: bool = False,
    colleague_granted: bool = False,
    caller_id: str = "analyst1",
    tool_enabled: bool = True,
    source_enabled: bool = True,
    connections_mode: str = "all",
) -> dict:
    tag = uuid.uuid4().hex[:8]
    owner_id = f"owner_{tag}"
    users_repo().create(id=owner_id, email=f"{owner_id}@test.com", name="Owner")
    tool_group = user_groups_repo().create(name=f"runners-{tag}", description="tool group")
    user_group_members_repo().add_member(owner_id, tool_group["id"], source="admin")
    if colleague_granted:
        user_group_members_repo().add_member(caller_id, tool_group["id"], source="admin")
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id,
        name=f"Runner {tag}",
        transport="stdio",
        command="/bin/true",
        args=[],
        scope=scope,
        enabled=source_enabled,
    )
    tool_id = f"{source_id}.create_run"
    tools = tool_registry_repo()
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="create_run",
        exposed_name=f"runner_create_run_{tag}",
        mode=PASSTHROUGH,
        mutating=mutating,
        enabled=tool_enabled,
    )
    tools.add_grant(tool_id, tool_group["id"], allow_mutating=True if mutating else None)
    if scope == "per_user":
        per_user_secrets_repo().upsert(source_id, owner_id, "owner-personal-token")
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner_id,
        name="Runner Agent",
        slug=f"runner-{tag}",
        plugins_mode="all",
        connections_mode=connections_mode,
        tables_mode="all",
        memory_mode="all",
    )
    share = user_groups_repo().create(name=f"share-{tag}", description="agent share")
    user_group_members_repo().add_member(caller_id, share["id"], source="admin")
    resource_grants_repo().create(share["id"], "agent", agent_id, assigned_by=owner_id)
    return {
        "owner_id": owner_id,
        "caller_id": caller_id,
        "agent": agents_repo().get_by_id(agent_id),
        "tool_id": tool_id,
        "exposed": f"runner_create_run_{tag}",
        "source_id": source_id,
    }


def _owner_view(seed: dict, surface: str = "interactive"):
    return resolve_agent_toolset(
        seed["agent"], evaluated_user_id=seed["owner_id"], surface=surface, viewer="owner", engine="kai"
    )


def _caller_view(seed: dict, surface: str = "interactive", viewer: str = "person"):
    return resolve_agent_toolset(
        seed["agent"], evaluated_user_id=seed["caller_id"], surface=surface, viewer=viewer, engine="kai"
    )


def _modes(monkeypatch, modes: dict[str, str]) -> None:
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda agent_id: dict(modes))


def test_the_owner_has_a_granted_read_only_tool_available(seeded_app):
    seed = _seed()
    out = _owner_view(seed)
    assert out.check == "ok" and out.engine == "kai"
    (tool,) = out.tools
    assert tool.tool_id == seed["tool_id"] and tool.name == seed["exposed"]
    assert tool.status == "available" and tool.code is None
    assert out.summary.available == 1 and out.summary.limited == 0 and out.summary.unavailable == 0
    assert out.hidden_unavailable == 0


def test_an_engine_nobody_checks_is_not_checked_and_never_reads_as_an_empty_list(seeded_app):
    seed = _seed()
    out = resolve_agent_toolset(
        seed["agent"], evaluated_user_id=seed["owner_id"], surface="api", viewer="owner", engine="other"
    )
    assert out.check == "not_supported" and out.code == "not_supported"
    assert out.tools == [] and out.sources == []
    assert "not available for this engine" in out.message


def test_the_docker_engine_lists_the_owners_real_tool(seeded_app):
    seed = _seed()
    out = resolve_agent_toolset(
        seed["agent"], evaluated_user_id=seed["owner_id"], surface="interactive", viewer="owner", engine="docker"
    )
    assert out.check == "ok" and out.engine == "docker"
    (tool,) = out.tools
    assert tool.tool_id == seed["tool_id"] and tool.status == "available" and tool.asks_approval is True


def test_the_engine_comes_from_the_chat_provider_when_not_given(seeded_app, monkeypatch):
    seed = _seed()
    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    out = resolve_agent_toolset(seed["agent"], evaluated_user_id=seed["owner_id"], surface="api", viewer="owner")
    assert out.check == "ok" and out.engine == "docker"


def test_a_failure_in_the_check_is_failed_not_empty(seeded_app, monkeypatch):
    seed = _seed()

    def boom(*_a, **_k):
        raise RuntimeError("registry unreadable at http://10.0.0.1/secret")

    monkeypatch.setattr("app.api.mcp.tools_generator.passthrough_catalog", boom)
    out = _owner_view(seed)
    assert out.check == "failed" and out.code == "check_failed"
    assert out.tools == [] and out.hidden_unavailable == 0
    assert "10.0.0.1" not in json.dumps(out.model_dump())


def test_a_deactivated_owner_fails_the_check_with_its_code(seeded_app):
    seed = _seed()
    users_repo().update(seed["owner_id"], active=False)
    out = _caller_view(seed)
    assert out.check == "failed" and out.code == "agent_owner_deactivated"
    assert out.tools == []


def test_a_colleague_without_the_grant_is_only_counted(seeded_app):
    seed = _seed(scope="per_user")
    out = _caller_view(seed)
    assert out.check == "ok"
    assert out.tools == []
    assert out.hidden_unavailable == 1


def test_a_granted_colleague_not_signed_in_is_limited_with_a_sanitized_reason(seeded_app):
    seed = _seed(scope="per_user", colleague_granted=True)
    out = _caller_view(seed)
    (tool,) = out.tools
    assert tool.status == "limited" and tool.code == "credential_missing"
    dumped = json.dumps(out.model_dump())
    assert "http" not in dumped
    assert seed["source_id"] in dumped


def test_a_granted_colleague_signed_in_has_the_tool(seeded_app):
    seed = _seed(scope="per_user", colleague_granted=True)
    per_user_secrets_repo().upsert(seed["source_id"], seed["caller_id"], "colleague-token")
    (tool,) = _caller_view(seed).tools
    assert tool.status == "available"


def test_a_connection_kept_to_its_owner_is_unavailable_and_disclosed_to_the_granted_person(seeded_app, monkeypatch):
    seed = _seed(scope="per_user", colleague_granted=True)
    _modes(monkeypatch, {seed["source_id"]: "owner_only"})
    (tool,) = _caller_view(seed).tools
    assert tool.status == "unavailable" and tool.code == "owner_only"


def test_a_disabled_tool_is_named_to_its_owner_and_only_counted_for_a_colleague(seeded_app):
    seed = _seed(colleague_granted=True, tool_enabled=False)
    (owned,) = _owner_view(seed).tools
    assert owned.status == "unavailable" and owned.code == "tool_disabled"
    colleague = _caller_view(seed)
    assert colleague.tools == [] and colleague.hidden_unavailable == 1


def test_a_disabled_connection_is_unavailable_to_its_owner(seeded_app):
    seed = _seed(source_enabled=False)
    (tool,) = _owner_view(seed).tools
    assert tool.status == "unavailable" and tool.code == "source_disabled"


def test_a_scoped_connection_without_registered_tools_is_named_to_the_owner(seeded_app):
    seed = _seed(connections_mode="selected")
    other = f"src_empty_{uuid.uuid4().hex[:6]}"
    mcp_sources_repo().upsert(id=other, name="Empty connection", transport="stdio", command="/bin/true", args=[])
    agents_repo().set_scope(seed["agent"]["id"], [("connection", other)])
    out = _owner_view(seed)
    assert [(s.source_id, s.code) for s in out.sources] == [(other, "no_tools_registered")]
    assert out.tools == []


def test_a_mutating_tool_needs_approval_on_an_api_run_and_asks_on_an_interactive_one(seeded_app):
    seed = _seed(mutating=True)
    api = _owner_view(seed, surface="api")
    (tool,) = api.tools
    assert tool.status == "limited" and tool.code == "approval_required"
    interactive = _owner_view(seed, surface="interactive")
    (asked,) = interactive.tools
    assert asked.status == "available" and asked.asks_approval is True


def test_a_url_refusal_never_leaks_the_policy_detail(seeded_app, monkeypatch):
    from app.api.mcp_policy import SourceUrlRefused

    seed = _seed()

    def refuse(source):
        raise SourceUrlRefused(source, "address_in_blocked_range: 169.254.169.254")

    monkeypatch.setattr("app.api.mcp_policy.enforce_source_url_runtime_policy", refuse)
    out = _owner_view(seed)
    (tool,) = out.tools
    assert tool.status == "limited" and tool.code == "source_url_refused"
    dumped = json.dumps(out.model_dump())
    for leaked in ("169.254", "source_url_runtime_enforce", "url_policy_verdict", "address_in_blocked_range"):
        assert leaked not in dumped


def test_the_check_uses_no_rate_limit_allowance_and_no_upstream_call(seeded_app, monkeypatch):
    from unittest.mock import AsyncMock

    seed = _seed()

    def never(*_a, **_k):
        raise AssertionError("the diagnostic must not consume a rate-limit token")

    monkeypatch.setattr("app.api.mcp_policy.check_rate_limit", never)
    upstream = AsyncMock()
    monkeypatch.setattr("app.api.mcp.tools_generator.call_tool_async", upstream)
    monkeypatch.setattr("app.api.mcp_passthrough.call_tool_async", upstream)
    assert _owner_view(seed).check == "ok"
    upstream.assert_not_awaited()


def test_the_resolver_agrees_with_the_listing_on_who_gets_which_tools(seeded_app):
    from app.api.mcp.tools_generator import _visible_catalog_rows, passthrough_catalog

    seed = _seed(scope="per_user", colleague_granted=True)
    listed = {
        row["tool_id"] for row in _visible_catalog_rows(passthrough_catalog(), seed["owner_id"], seed["agent"]["id"])
    }
    resolved = {t.tool_id for t in _owner_view(seed).tools if t.status in ("available", "limited")}
    assert resolved == listed == {seed["tool_id"]}


@pytest.mark.parametrize("engine", ["kai", "docker"])
def test_one_request_reads_the_same_verdicts_as_a_check_per_tool(seeded_app, engine):
    from src.request_memo import request_memo

    seed = _seed(scope="per_user", mutating=True, colleague_granted=True)
    tools = tool_registry_repo()
    readonly_group = user_groups_repo().create(name=f"readers-{uuid.uuid4().hex[:8]}", description="no writes")
    for member in (seed["owner_id"], seed["caller_id"]):
        user_group_members_repo().add_member(member, readonly_group["id"], source="admin")
    for name, enabled in (("delete_run", True), ("archive_run", False)):
        tool_id = f"{seed['source_id']}.{name}"
        tools.upsert(
            tool_id=tool_id,
            source_id=seed["source_id"],
            original_name=name,
            exposed_name=f"{name}_{uuid.uuid4().hex[:6]}",
            mode=PASSTHROUGH,
            mutating=True,
            enabled=enabled,
        )
        tools.add_grant(tool_id, readonly_group["id"])
    per_user_secrets_repo().upsert(seed["source_id"], seed["caller_id"], "caller-token")

    def views():
        return [
            resolve_agent_toolset(
                seed["agent"], evaluated_user_id=person, surface="api", viewer=viewer, engine=engine
            ).model_dump(exclude={"checked_at"})
            for person, viewer in ((seed["owner_id"], "owner"), (seed["caller_id"], "person"))
        ]

    per_tool = views()
    with request_memo():
        batched = views()
    assert batched == per_tool
    assert {t["code"] for view in per_tool for t in view["tools"]} >= {"tool_disabled", "mutating_not_allowed"}
