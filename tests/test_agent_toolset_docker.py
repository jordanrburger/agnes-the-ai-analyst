from __future__ import annotations

import uuid
from typing import Literal

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from mcp.server.mcpserver import MCPServer

from app.auth import admin_gate
from app.auth.access import is_user_admin
from app.chat.types import Surface
from cli.mcp import _dynamic_passthrough as registrar
from src.agent_tool_preflight import resolve_agent_toolset, run_start_toolset, toolset_text
from src.db import SYSTEM_ADMIN_GROUP
from src.repositories import (
    agents_repo,
    chat_session_repo,
    mcp_sources_repo,
    ticket_repo,
    tool_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.tool_registry import PASSTHROUGH

GOOD_SCHEMA = {"type": "object", "properties": {"q": {"type": "string"}}}


@pytest.fixture(autouse=True)
def _vault_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


def _person(user_id: str, *, admin: bool = False) -> str:
    users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    if admin:
        group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
        user_group_members_repo().add_member(user_id, group["id"], source="system_seed")
    return user_id


def _group(*members: str) -> str:
    group = user_groups_repo().create(name=f"g-{uuid.uuid4().hex[:8]}", description="tools")
    for member in members:
        user_group_members_repo().add_member(member, group["id"], source="admin")
    return group["id"]


def _source(name: str, *, scope: str = "shared") -> str:
    source_id = f"src_{uuid.uuid4().hex[:8]}"
    mcp_sources_repo().upsert(id=source_id, name=name, transport="stdio", command="/bin/true", args=[], scope=scope)
    return source_id


def _tool(
    source_id: str,
    exposed: str,
    group_id: str | None,
    *,
    schema=GOOD_SCHEMA,
    mutating: bool = False,
    allow_mutating: bool | None = None,
) -> str:
    tool_id = f"{source_id}.{exposed}"
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name=exposed,
        exposed_name=exposed,
        mode=PASSTHROUGH,
        mutating=mutating,
        input_schema=schema,
    )
    if group_id is not None:
        tool_registry_repo().add_grant(tool_id, group_id, allow_mutating=allow_mutating)
    return tool_id


def _agent(owner_id: str, **modes) -> dict:
    agent_id = str(uuid.uuid4())
    fields = dict(
        id=agent_id,
        owner_user_id=owner_id,
        name="Docker Agent",
        slug=f"docker-{uuid.uuid4().hex[:8]}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    fields.update(modes)
    agents_repo().create(**fields)
    return agents_repo().get_by_id(agent_id)


def _broker_listing(seeded_app, agent: dict, driver_id: str) -> list[dict]:
    session = chat_session_repo().create_session(
        user_email=f"{driver_id}@test.com", surface=Surface.WEB, agent_id=agent["id"]
    )
    ticket = ticket_repo().mint(session.id, "mcp", ttl_seconds=60)
    response = seeded_app["client"].post(
        "/api/broker/agnes-mcp",
        headers={"Authorization": f"Bearer {ticket}"},
        json={"method": "GET", "path": "/api/mcp/passthrough/tools"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _stdio_registry(rows: list[dict], monkeypatch):
    server = MCPServer("drift")
    result = registrar.register_passthrough_rows(server, rows)
    paths: list[str] = []

    def record(path, payload):
        paths.append(path)
        return {"text": "ok"}

    monkeypatch.setattr(registrar, "api_post_json", record)
    bindings: dict[str, str] = {}
    schemas: dict[str, dict] = {}
    for tool in server._tool_manager.list_tools():
        paths.clear()
        tool.fn()
        bindings[tool.name] = paths[0].split("/tools/", 1)[1].rsplit("/call", 1)[0]
        schemas[tool.name] = tool.parameters
    assert bindings == result.registered
    return result, bindings, schemas


def _docker_view(
    agent: dict, person_id: str, surface: Literal["interactive", "api"] = "interactive", viewer: str = "admin"
):
    return resolve_agent_toolset(agent, evaluated_user_id=person_id, surface=surface, viewer=viewer, engine="docker")


def _assert_matches_registry(agent, person_id, rows, monkeypatch):
    result, bindings, schemas = _stdio_registry(rows, monkeypatch)
    out = _docker_view(agent, person_id)
    assert out.check == "ok" and out.engine == "docker"
    served = {t.tool_id: f"{t.source_name}.{t.name}" for t in out.tools if t.status in ("available", "limited")}
    assert set(served) == set(bindings.values())
    assert set(served.values()) == set(bindings)
    for row in rows:
        client = f"{row['source_name']}.{row['exposed_name']}"
        if client in schemas and row["input_schema"]:
            assert schemas[client] == row["input_schema"]
    return out


def test_two_sources_exposing_the_same_name_both_survive_everywhere(seeded_app, monkeypatch):
    owner = _person("dk_owner_1")
    group = _group(owner)
    first = _tool(_source("Alpha"), "search", group)
    second = _tool(_source("Beta"), "search", group)
    agent = _agent(owner)
    rows = _broker_listing(seeded_app, agent, owner)
    assert {f"{r['source_name']}.{r['exposed_name']}" for r in rows} == {"Alpha.search", "Beta.search"}
    out = _assert_matches_registry(agent, owner, rows, monkeypatch)
    assert {t.tool_id for t in out.tools if t.status == "available"} == {first, second}


def test_a_duplicate_full_client_name_keeps_one_row_in_the_listing_the_registrar_and_the_resolver(
    seeded_app, monkeypatch
):
    from app.api import mcp_passthrough

    owner = _person("dk_owner_2")
    group = _group(owner)
    alpha = _source("Alpha")
    first = _tool(alpha, "search", group)
    second = _tool(alpha, "lookup", group)
    tool_registry_repo().upsert(
        tool_id=second,
        source_id=alpha,
        original_name="lookup",
        exposed_name="search",
        mode=PASSTHROUGH,
        input_schema=GOOD_SCHEMA,
    )
    agent = _agent(owner)
    listing = mcp_passthrough.docker_listing(mcp_passthrough.agent_call_authority(owner, agent["id"]))
    assert len(listing.entries) == 1
    (loser,) = listing.skipped
    assert listing.skipped[loser] == "name_collision"
    assert {listing.entries[0].tool_id, loser} == {first, second}
    out = _docker_view(agent, owner)
    by_id = {t.tool_id: t for t in out.tools}
    assert by_id[loser].status == "unavailable" and by_id[loser].code == "name_collision"
    assert by_id[listing.entries[0].tool_id].status == "available"
    registry, _, _ = _stdio_registry([e.model_dump(mode="json") for e in listing.entries], monkeypatch)
    assert list(registry.registered.values()) == [listing.entries[0].tool_id]


def test_the_registrar_rejects_a_repeated_client_name_without_losing_the_rest(monkeypatch):
    rows = [
        {"tool_id": "s.a", "source_name": "S", "exposed_name": "x", "input_schema": None},
        {"tool_id": "s.b", "source_name": "S", "exposed_name": "x", "input_schema": None},
        {"tool_id": "s.c", "source_name": "S", "exposed_name": "y", "input_schema": None},
    ]
    result, bindings, _ = _stdio_registry(rows, monkeypatch)
    assert bindings == {"S.x": "s.a", "S.y": "s.c"}
    assert result.rejected == {"s.b": "name_collision"}


def test_rejected_rows_are_unavailable_and_good_rows_around_them_survive(seeded_app, monkeypatch):
    owner = _person("dk_owner_3")
    group = _group(owner)
    source = _source("Gamma")
    before = _tool(source, "a_before", group)
    bad_schema = _tool(source, "b_bad_schema", group, schema={"type": "object", "properties": {}, "required": 7})
    callable_fails = _tool(source, "c_callable", group)
    add_fails = _tool(source, "d_add", group)
    after = _tool(source, "e_after", group)

    original_make = registrar._make_rest_passthrough_callable

    def make(tool_id, schema):
        if tool_id == callable_fails:
            raise TypeError("cannot build")
        return original_make(tool_id, schema)

    original_add = MCPServer.add_tool

    def add(self, fn, *args, name=None, **kwargs):
        if name == "Gamma.d_add":
            raise RuntimeError("registry refused")
        return original_add(self, fn, *args, name=name, **kwargs)

    monkeypatch.setattr(registrar, "_make_rest_passthrough_callable", make)
    monkeypatch.setattr(MCPServer, "add_tool", add)
    agent = _agent(owner)
    rows = _broker_listing(seeded_app, agent, owner)
    assert bad_schema not in {r["tool_id"] for r in rows}
    out = _assert_matches_registry(agent, owner, rows, monkeypatch)
    by_id = {t.tool_id: t for t in out.tools}
    assert by_id[before].status == "available" and by_id[after].status == "available"
    assert (by_id[bad_schema].status, by_id[bad_schema].code) == ("unavailable", "schema_invalid")
    assert (by_id[callable_fails].status, by_id[callable_fails].code) == ("unavailable", "registration_failed")
    assert (by_id[add_fails].status, by_id[add_fails].code) == ("unavailable", "registration_failed")


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {}, "required": 7},
        {"type": "object", "properties": [], "required": []},
        {"type": "object", "properties": {}, "required": [1]},
        ["not", "an", "object"],
    ],
)
def test_one_schema_policy_for_the_listing_the_registrar_and_the_resolver(seeded_app, monkeypatch, schema):
    owner = _person(f"dk_owner_s_{uuid.uuid4().hex[:6]}")
    group = _group(owner)
    source = _source("Delta")
    good = _tool(source, "good", group)
    bad = _tool(source, "bad", group, schema=schema)
    agent = _agent(owner)
    rows = _broker_listing(seeded_app, agent, owner)
    assert {r["tool_id"] for r in rows} == {good}
    server = MCPServer("policy")
    forced = registrar.register_passthrough_rows(
        server, [{"tool_id": bad, "source_name": "Delta", "exposed_name": "bad", "input_schema": schema}]
    )
    assert forced.registered == {} and forced.rejected == {bad: "schema_invalid"}
    out = _docker_view(agent, owner)
    by_id = {t.tool_id: t for t in out.tools}
    assert (by_id[bad].status, by_id[bad].code) == ("unavailable", "schema_invalid")


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": None, "required": None},
        {"type": "object", "properties": {"a": 7}},
    ],
)
def test_shapes_that_work_today_still_register_and_invoke_on_rest_and_stdio(seeded_app, monkeypatch, schema):
    from unittest.mock import AsyncMock, patch

    from connectors.mcp.client import ToolCallResult

    owner = _person(f"dk_owner_t_{uuid.uuid4().hex[:6]}")
    group = _group(owner)
    tool_id = _tool(_source("Sigma"), "legacy", group, schema=schema)
    agent = _agent(owner)
    rows = _broker_listing(seeded_app, agent, owner)
    assert [r["tool_id"] for r in rows] == [tool_id]
    out = _assert_matches_registry(agent, owner, rows, monkeypatch)
    assert out.tools[0].status == "available"
    token = seeded_app["admin_token"]
    upstream = AsyncMock(return_value=ToolCallResult(text="ok", data=None, is_error=False))
    with patch("app.api.mcp_passthrough.call_tool_async", new=upstream):
        response = seeded_app["client"].post(
            f"/api/mcp/passthrough/tools/{tool_id}/call",
            headers={"Authorization": f"Bearer {token}"},
            json={"arguments": {}},
        )
    assert response.status_code == 200, response.text
    assert response.json()["is_error"] is False


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {"__x": {"type": "string"}}},
        {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["missing"]},
    ],
)
def test_arguments_the_stdio_server_cannot_forward_are_unsupported_not_invalid(seeded_app, monkeypatch, schema):
    owner = _person(f"dk_owner_u_{uuid.uuid4().hex[:6]}")
    group = _group(owner)
    good = _tool(_source("Upsilon"), "good", group)
    bad = _tool(_source("Phi"), "bad", group, schema=schema)
    agent = _agent(owner)
    rows = _broker_listing(seeded_app, agent, owner)
    assert {r["tool_id"] for r in rows} == {good}
    forced = registrar.register_passthrough_rows(
        MCPServer("unsupported"),
        [{"tool_id": bad, "source_name": "Phi", "exposed_name": "bad", "input_schema": schema}],
    )
    assert forced.rejected == {bad: "schema_unsupported"}
    by_id = {t.tool_id: t for t in _docker_view(agent, owner).tools}
    assert (by_id[bad].status, by_id[bad].code) == ("unavailable", "schema_unsupported")
    assert by_id[good].status == "available"


def test_a_null_schema_is_a_parameterless_tool_in_every_place(seeded_app, monkeypatch):
    owner = _person("dk_owner_4")
    group = _group(owner)
    tool = _tool(_source("Epsilon"), "bare", group, schema=None)
    agent = _agent(owner)
    rows = _broker_listing(seeded_app, agent, owner)
    assert [r["tool_id"] for r in rows] == [tool]
    out = _assert_matches_registry(agent, owner, rows, monkeypatch)
    assert out.tools[0].status == "available"


def test_a_listing_failure_is_a_failed_check_never_an_empty_success(seeded_app, monkeypatch):
    owner = _person("dk_owner_5")
    _tool(_source("Zeta"), "t", _group(owner))
    agent = _agent(owner)

    def boom(*_a, **_k):
        raise RuntimeError("database away")

    monkeypatch.setattr("app.api.mcp_passthrough.docker_listing", boom)
    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    out = _docker_view(agent, owner)
    assert out.check == "failed" and out.code == "check_failed" and out.tools == []
    snapshot = run_start_toolset(agent, owner, "api")
    assert snapshot["tools_check"] == "failed"


def test_a_registry_failure_is_a_failed_check_never_an_empty_success(seeded_app, monkeypatch):
    owner = _person("dk_owner_6")
    _tool(_source("Eta"), "t", _group(owner))
    agent = _agent(owner)

    def boom(*_a, **_k):
        raise RuntimeError("registry away")

    monkeypatch.setattr(registrar, "register_passthrough_rows", boom)
    out = _docker_view(agent, owner)
    assert out.check == "failed" and out.tools == []


def test_an_admin_owner_on_the_default_agent_has_the_admin_gate_closed_like_the_real_replay(seeded_app, monkeypatch):
    owner = _person("dk_admin_owner", admin=True)
    group = _group(owner)
    granted = _tool(_source("Theta"), "granted", group)
    ungranted = _tool(_source("Iota"), "ungranted", None)
    agent = _agent(owner, is_default=True)
    rows = _broker_listing(seeded_app, agent, owner)
    assert {r["tool_id"] for r in rows} == {granted}
    out = _assert_matches_registry(agent, owner, rows, monkeypatch)
    assert ungranted not in {t.tool_id for t in out.tools}


def test_a_narrowed_non_default_agent_is_restricted_like_the_real_replay(seeded_app, monkeypatch):
    owner = _person("dk_owner_7", admin=True)
    group = _group(owner)
    inside = _tool(_source("Kappa"), "inside", group)
    outside_source = _source("Lambda")
    _tool(outside_source, "outside", group)
    agent = _agent(owner, connections_mode="selected")
    agents_repo().set_scope(agent["id"], [("connection", inside.split(".")[0])])
    agent = agents_repo().get_by_id(agent["id"])
    rows = _broker_listing(seeded_app, agent, owner)
    assert {r["tool_id"] for r in rows} == {inside}
    out = _assert_matches_registry(agent, owner, rows, monkeypatch)
    assert {t.tool_id for t in out.tools if t.status != "unavailable"} == {inside}


def test_a_colleague_driving_the_owners_agent_is_evaluated_like_the_real_replay(seeded_app, monkeypatch):
    owner = _person("dk_owner_8")
    colleague = _person("dk_colleague_8")
    group = _group(owner, colleague)
    shared = _tool(_source("Mu"), "shared_tool", group)
    personal_source = _source("Nu", scope="per_user")
    _tool(personal_source, "personal_tool", group)
    owners_only = _tool(_source("Pi"), "owners_tool", _group(owner))
    agent = _agent(owner)
    rows = _broker_listing(seeded_app, agent, colleague)
    listed = {r["tool_id"] for r in rows}
    assert shared in listed
    assert owners_only not in listed
    _assert_matches_registry(agent, colleague, rows, monkeypatch)


def test_a_deactivated_owner_fails_the_check_with_its_own_code(seeded_app):
    owner = _person("dk_owner_9")
    _tool(_source("Xi"), "t", _group(owner))
    agent = _agent(owner)
    users_repo().update(owner, active=False)
    out = _docker_view(agent, "analyst1")
    assert out.check == "failed" and out.code == "agent_owner_deactivated"


def test_the_inspection_leaves_every_gate_state_as_it_found_it(seeded_app, monkeypatch):
    owner = _person("dk_admin_owner_2", admin=True)
    _tool(_source("Omicron"), "t", _group(owner))
    agent = _agent(owner, is_default=True)
    from app.api import mcp_passthrough

    seen = {}
    real = mcp_passthrough.docker_listing

    def spy(authority):
        seen["inspector"] = is_user_admin("admin1")
        seen["owner"] = is_user_admin(owner)
        return real(authority)

    monkeypatch.setattr(mcp_passthrough, "docker_listing", spy)
    assert is_user_admin(owner) is True
    _docker_view(agent, owner)
    assert seen == {"inspector": True, "owner": True}
    assert is_user_admin(owner) is True
    assert admin_gate.is_admin_closed_subject(owner) is False


def test_the_broker_closes_the_gate_for_the_listing_and_keeps_it_open_for_an_admin_read(seeded_app, monkeypatch):
    import app.api.broker as broker_mod

    owner = _person("dk_admin_owner_3", admin=True)
    _tool(_source("Pi"), "t", _group(owner))
    agent = _agent(owner, is_default=True)
    seen: list[bool] = []
    original = broker_mod._mint_identity_jwt

    def spy(session_id, *, admin_gate_closed=True):
        seen.append(admin_gate_closed)
        return original(session_id, admin_gate_closed=admin_gate_closed)

    monkeypatch.setattr(broker_mod, "_mint_identity_jwt", spy)
    _broker_listing(seeded_app, agent, owner)
    assert seen == [True]
    session = chat_session_repo().create_session(
        user_email=f"{owner}@test.com", surface=Surface.WEB, agent_id=agent["id"]
    )
    ticket = ticket_repo().mint(session.id, "main", ttl_seconds=60)
    response = seeded_app["client"].post(
        "/api/broker/agnes-api",
        headers={"Authorization": f"Bearer {ticket}"},
        json={"method": "GET", "path": "/api/admin/agents"},
    )
    assert response.status_code == 200, response.text
    assert seen == [True, False]


def _approval_world(*, mutating: bool = False, allow_mutating: bool | None = None):
    owner = _person(f"dk_appr_{uuid.uuid4().hex[:6]}")
    group = _group(owner)
    source_id = _source("Rho")
    tool_id = _tool(source_id, "act", group, mutating=mutating, allow_mutating=allow_mutating)
    return owner, _agent(owner), tool_id, source_id


def _only_tool(out):
    (tool,) = out.tools
    return tool


def test_every_docker_passthrough_asks_approval_on_an_api_run_even_when_read_only(seeded_app, monkeypatch):
    owner, agent, tool_id, _ = _approval_world(mutating=False)
    monkeypatch.setattr("app.chat.tool_approvals._approved_keys", lambda agent_id: set())
    tool = _only_tool(_docker_view(agent, owner, surface="api"))
    assert (tool.status, tool.code) == ("limited", "approval_required")
    assert tool.mutating is False


def test_a_tool_level_approval_makes_it_available(seeded_app, monkeypatch):
    owner, agent, tool_id, _ = _approval_world()
    monkeypatch.setattr("app.chat.tool_approvals._approved_keys", lambda agent_id: {f"tool:{tool_id}"})
    tool = _only_tool(_docker_view(agent, owner, surface="api"))
    assert (tool.status, tool.code, tool.asks_approval) == ("available", None, False)


def test_a_source_level_approval_makes_it_available(seeded_app, monkeypatch):
    owner, agent, _, source_id = _approval_world()
    monkeypatch.setattr("app.chat.tool_approvals._approved_keys", lambda agent_id: {f"source:{source_id}"})
    tool = _only_tool(_docker_view(agent, owner, surface="api"))
    assert (tool.status, tool.code) == ("available", None)


def test_a_schedule_gets_approvals_for_the_tools_it_names_and_is_stopped_by_one_that_can_never_run_unattended(
    seeded_app, monkeypatch
):
    from app.chat.schedule_tools import check_schedule_tools

    owner = _person("dk_schedule_owner")
    group = _group(owner)
    source_id = _source("Mail")
    read = _tool(source_id, "search_threads", group)
    send = _tool(source_id, "send_message", group, mutating=True, allow_mutating=True)
    agent = _agent(owner)
    monkeypatch.setattr("app.chat.tool_approvals._approved_keys", lambda agent_id: set())

    ready = check_schedule_tools(agent, owner, ["search_threads", "mcp__agnes__Mail.search_threads", "Read"])
    assert (ready.keys, ready.blockers, ready.unchecked) == ([f"tool:{read}"], [], False)

    blocked = check_schedule_tools(agent, owner, ["search_threads", "send_message", "mcp__agnes__Mail.nope"])
    assert blocked.keys == [f"tool:{read}"]
    assert [(b["name"], b["code"]) for b in blocked.blockers] == [
        ("send_message", "always_asks"),
        ("mcp__agnes__Mail.nope", "unknown_tool"),
    ]
    assert f"tool:{send}" not in blocked.keys

    monkeypatch.setattr("app.chat.tool_approvals._approved_keys", lambda agent_id: {f"tool:{read}"})
    standing = check_schedule_tools(agent, owner, ["search_threads", "agent_schedule_list"])
    assert standing.keys == [f"tool:{read}"]
    assert [(b["name"], b["code"]) for b in standing.blockers] == [("agent_schedule_list", "live_chat_only")]

    _tool(_source("Mail2"), "search_threads", group)
    shared = check_schedule_tools(agent, owner, ["search_threads", "Mail.search_threads"])
    assert [(b["name"], b["code"]) for b in shared.blockers] == [("search_threads", "approval_ambiguous")]
    assert shared.keys == [f"tool:{read}"]


def test_an_ambiguous_name_cannot_be_approved_in_advance(seeded_app, monkeypatch):
    owner, agent, tool_id, source_id = _approval_world()
    index = [
        {"tool_id": tool_id, "source_id": source_id, "source_name": "Rho", "exposed_name": "act", "mutating": False},
        {"tool_id": "other.act", "source_id": "other", "source_name": "Rho", "exposed_name": "act", "mutating": False},
    ]
    monkeypatch.setattr("app.chat.tool_approvals._passthrough_index", lambda: index)
    monkeypatch.setattr("app.chat.tool_approvals._approved_keys", lambda agent_id: {f"tool:{tool_id}"})
    tool = _only_tool(_docker_view(agent, owner, surface="api"))
    assert (tool.status, tool.code) == ("limited", "approval_ambiguous")


def test_the_approval_lookup_uses_the_exact_namespaced_frame_with_the_native_naming(seeded_app, monkeypatch):
    from app.chat import tool_approvals

    owner, agent, _, _ = _approval_world()
    calls = []
    original = tool_approvals.approved_grant_key_for_frame

    def spy(frame, agent_id, *, engine=False):
        calls.append((frame, engine))
        return original(frame, agent_id, engine=engine)

    monkeypatch.setattr(tool_approvals, "approved_grant_key_for_frame", spy)
    _docker_view(agent, owner, surface="api")
    assert calls == [("mcp__agnes__Rho.act", False)]


def test_an_interactive_run_marks_the_tool_as_asking_without_judging_approval(seeded_app):
    owner, agent, _, _ = _approval_world()
    tool = _only_tool(_docker_view(agent, owner, surface="interactive"))
    assert (tool.status, tool.code, tool.asks_approval) == ("available", None, True)


def test_an_access_refusal_outranks_a_saved_approval(seeded_app, monkeypatch):
    owner, agent, tool_id, _ = _approval_world(mutating=True)
    monkeypatch.setattr("app.chat.tool_approvals._approved_keys", lambda agent_id: {f"tool:{tool_id}"})
    tool = _only_tool(_docker_view(agent, owner, surface="api"))
    assert (tool.status, tool.code) == ("limited", "mutating_not_allowed")


def test_a_forward_refusal_outranks_a_saved_approval(seeded_app, monkeypatch):
    from app.api.mcp_policy import SourceUrlRefused

    owner, agent, tool_id, _ = _approval_world()
    monkeypatch.setattr("app.chat.tool_approvals._approved_keys", lambda agent_id: {f"tool:{tool_id}"})

    def refuse(source):
        raise SourceUrlRefused(source, "address_in_blocked_range: 10.0.0.1")

    monkeypatch.setattr("app.api.mcp_policy.enforce_source_url_runtime_policy", refuse)
    tool = _only_tool(_docker_view(agent, owner, surface="api"))
    assert (tool.status, tool.code) == ("limited", "source_url_refused")


def test_the_approval_text_no_longer_claims_a_read_only_tool_changes_data():
    message, remedy = toolset_text("approval_required", "Rho")
    assert "changes data" not in message
    assert "approved in advance" in message and remedy


def test_the_shipped_consumers_agree_on_limited_hidden_and_failed_cases(seeded_app, monkeypatch):
    from cli.tool_preflight_text import toolset_lines
    from tests.test_agent_tools_api import _seed

    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    monkeypatch.setattr("app.chat.tool_approvals._approved_keys", lambda agent_id: set())
    env = _seed(seeded_app, scope="per_user", colleague_granted=False)
    client = env["client"]
    agent = agents_repo().get_by_id(env["agent_id"])

    own = client.get(f"/api/v1/agents/{env['agent_id']}/tools?surface=api", headers=env["owner"]).json()
    admin = client.get(
        f"/api/admin/agents/{env['agent_id']}/tools?user={env['owner_id']}&surface=api", headers=env["admin"]
    ).json()
    snapshot = run_start_toolset(agent, env["owner_id"], "api")
    assert own["check"] == admin["check"] == snapshot["tools_check"] == "ok"
    assert own["engine"] == admin["engine"] == snapshot["tools_engine"] == "docker"
    assert [(t["tool_id"], t["status"], t["code"]) for t in own["tools"]] == [
        (env["tool_id"], "limited", "approval_required")
    ]
    assert [(t["tool_id"], t["status"], t["code"]) for t in admin["tools"]] == [
        (env["tool_id"], "limited", "approval_required")
    ]
    assert [t["tool_id"] for t in snapshot["tools_limited"]] == [env["tool_id"]]
    assert [t["code"] for t in snapshot["tools_limited"]] == ["approval_required"]
    assert toolset_lines(snapshot)

    hidden_own = client.get(f"/api/v1/agents/{env['agent_id']}/tools?surface=api", headers=env["analyst"]).json()
    hidden_admin = client.get(
        f"/api/admin/agents/{env['agent_id']}/tools?user=analyst@test.com&surface=api", headers=env["admin"]
    ).json()
    hidden_snapshot = run_start_toolset(agent, "analyst1", "api")
    assert hidden_own["hidden_unavailable"] == hidden_snapshot["tools_hidden_unavailable"] == 1
    assert hidden_admin["hidden_unavailable"] == 0
    assert [(t["tool_id"], t["status"], t["code"]) for t in hidden_admin["tools"]] == [
        (env["tool_id"], "unavailable", "no_grant_for_you")
    ]
    assert hidden_own["tools"] == [] and hidden_snapshot["tools_unavailable"] == []

    def boom(*_a, **_k):
        raise RuntimeError("away")

    monkeypatch.setattr("app.api.mcp_passthrough.docker_listing", boom)
    failed_own = client.get(f"/api/v1/agents/{env['agent_id']}/tools", headers=env["owner"]).json()
    failed_admin = client.get(
        f"/api/admin/agents/{env['agent_id']}/tools?user={env['owner_id']}", headers=env["admin"]
    ).json()
    failed_snapshot = run_start_toolset(agent, env["owner_id"], "interactive")
    assert failed_own["check"] == failed_admin["check"] == failed_snapshot["tools_check"] == "failed"
    assert failed_own["tools"] == [] and failed_admin["tools"] == []
    assert any("check failed" in line for line in toolset_lines(failed_snapshot))


def test_agnes_agent_tools_itself_prints_the_docker_result(seeded_app, monkeypatch):
    from unittest.mock import patch

    from cli.main import app as cli_app
    from tests._cli import CliRunner
    from tests.test_agent_tools_api import _seed

    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    env = _seed(seeded_app)

    def through_the_app(path, params=None):
        return env["client"].get(path, params=params, headers=env["owner"])

    with patch("cli.commands.agent.api_get", side_effect=through_the_app):
        result = CliRunner().invoke(cli_app, ["agent", "tools", env["slug"], "--surface", "api"])
    assert result.exit_code == 0, result.output
    assert "runner_create_run_" in result.output
    assert "limited" in result.output and "approval" in result.output.lower()


def test_native_foundation_isolation_leaves_the_docker_answer_and_gate_state_alone(seeded_app, monkeypatch):
    from app.auth.run_identity import NATIVE_FOUNDATION, diagnostic_authority, run_shape

    owner = _person("dk_admin_owner_4", admin=True)
    _tool(_source("Tau"), "t", _group(owner))
    agent = _agent(owner, is_default=True)
    native = diagnostic_authority(agent, owner, run_shape(agent, owner, NATIVE_FOUNDATION))
    assert native.is_admin is False
    assert is_user_admin(owner) is True
    before = _docker_view(agent, owner)
    again = _docker_view(agent, owner)
    assert [(t.tool_id, t.status) for t in before.tools] == [(t.tool_id, t.status) for t in again.tools]
    assert is_user_admin(owner) is True
    assert admin_gate.is_admin_closed_subject(owner) is False
