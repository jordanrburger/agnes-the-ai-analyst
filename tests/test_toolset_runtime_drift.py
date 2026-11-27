from __future__ import annotations

import uuid

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from app.api.mcp.tools_generator import PassthroughRefusal, _authorize_call
from app.api.mcp_policy import SourceUrlRefused
from app.auth.session_principal import AgentPrincipal
from src.agent_scope_intersection import resolve_agent_authority
from src.agent_tool_preflight import resolve_agent_toolset
from src.repositories import (
    agents_repo,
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
    monkeypatch.setattr("app.api.mcp_policy.check_rate_limit", lambda *a, **k: None)


def _seed(
    *,
    scope: str = "shared",
    mutating: bool = False,
    colleague_granted: bool = False,
    colleague_reads: bool = False,
    owner_may_write: bool = False,
    source_enabled: bool = True,
    connections_mode: str = "all",
) -> dict:
    tag = uuid.uuid4().hex[:8]
    owner_id = f"owner_{tag}"
    users_repo().create(id=owner_id, email=f"{owner_id}@test.com", name="Owner")
    group = user_groups_repo().create(name=f"drift-{tag}", description="g")
    user_group_members_repo().add_member(owner_id, group["id"], source="admin")
    if colleague_granted:
        user_group_members_repo().add_member("analyst1", group["id"], source="admin")
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id,
        name=f"Drift {tag}",
        transport="stdio",
        command="/bin/true",
        args=[],
        scope=scope,
        enabled=source_enabled,
    )
    tool_id = f"{source_id}.act"
    tools = tool_registry_repo()
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="act",
        exposed_name=f"drift_act_{tag}",
        mode=PASSTHROUGH,
        mutating=mutating,
    )
    tools.add_grant(tool_id, group["id"], allow_mutating=owner_may_write)
    if colleague_reads:
        readers = user_groups_repo().create(name=f"drift-readers-{tag}", description="g")
        user_group_members_repo().add_member("analyst1", readers["id"], source="admin")
        tools.add_grant(tool_id, readers["id"], allow_mutating=False)
    if scope == "per_user":
        per_user_secrets_repo().upsert(source_id, owner_id, "owner-token")
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner_id,
        name="Drift Agent",
        slug=f"drift-{tag}",
        plugins_mode="all",
        connections_mode=connections_mode,
        tables_mode="all",
        memory_mode="all",
    )
    return {"owner_id": owner_id, "agent_id": agent_id, "tool_id": tool_id, "source_id": source_id}


def _runtime_refused(seed: dict, person_id: str) -> bool:
    caller = person_id
    if person_id != seed["owner_id"] or seed.get("narrowed"):
        owner = users_repo().get_by_id(seed["owner_id"])
        agent = agents_repo().get_by_id(seed["agent_id"])
        caller = AgentPrincipal(
            session_id="drift",
            agent_id=seed["agent_id"],
            owner_user_id=seed["owner_id"],
            owner_email=owner["email"],
            intersection=resolve_agent_authority(agent["id"]),
            caller_user_id=person_id,
            caller_email=f"{person_id}@test.com",
        )
    try:
        _authorize_call(
            source=None,
            original_name=None,
            arguments={},
            caller=caller,
            tool_id=seed["tool_id"],
            caller_agent_id=seed["agent_id"],
            row=None,
            headers=None,
        )
    except PassthroughRefusal:
        return True
    return False


def _resolved(seed: dict, person_id: str):
    out = resolve_agent_toolset(
        agents_repo().get_by_id(seed["agent_id"]),
        evaluated_user_id=person_id,
        surface="interactive",
        viewer="admin",
        engine="docker",
    )
    assert out.check == "ok"
    return next((t for t in out.tools if t.tool_id == seed["tool_id"]), None)


def _refuse_url(source):
    raise SourceUrlRefused(source, "address_in_blocked_range: 10.0.0.1")


def _case_available():
    return _seed(), "owner", None


def _case_no_grant():
    return _seed(scope="per_user"), "analyst1", None


def _case_no_grant_on_a_shared_connection():
    return _seed(), "analyst1", None


def _case_colleague_may_not_write():
    return _seed(mutating=True, owner_may_write=True, colleague_reads=True), "analyst1", None


def _case_source_disabled():
    return _seed(source_enabled=False), "owner", None


def _case_source_missing():
    seed = _seed()
    mcp_sources_repo().delete(seed["source_id"])
    return seed, "owner", None


def _case_url_refused():
    return _seed(), "owner", ("app.api.mcp_policy.enforce_source_url_runtime_policy", _refuse_url)


def _case_credential_missing():
    return _seed(scope="per_user", colleague_granted=True), "analyst1", None


def _case_write_not_allowed():
    return _seed(mutating=True), "owner", None


def _case_not_attached():
    seed = _seed(connections_mode="selected")
    other = f"src_other_{uuid.uuid4().hex[:6]}"
    mcp_sources_repo().upsert(id=other, name="Other", transport="stdio", command="/bin/true", args=[])
    agents_repo().set_scope(seed["agent_id"], [("connection", other)])
    seed["narrowed"] = True
    return seed, "owner", None


CASES = [
    pytest.param(_case_available, "available", None, False, id="available"),
    pytest.param(_case_no_grant, "unavailable", "no_grant_for_you", True, id="no_grant"),
    pytest.param(_case_no_grant_on_a_shared_connection, "unavailable", "no_grant_for_you", True, id="no_grant_shared"),
    pytest.param(_case_colleague_may_not_write, "limited", "mutating_not_allowed_for_you", True, id="colleague_write"),
    pytest.param(_case_source_disabled, "unavailable", "source_disabled", True, id="source_disabled"),
    pytest.param(_case_source_missing, "unavailable", "source_missing", True, id="source_missing"),
    pytest.param(_case_url_refused, "limited", "source_url_refused", True, id="source_url_refused"),
    pytest.param(_case_credential_missing, "limited", "credential_missing", True, id="credential_missing"),
    pytest.param(_case_write_not_allowed, "limited", "mutating_not_allowed", True, id="write_not_allowed"),
    pytest.param(_case_not_attached, None, None, True, id="not_attached"),
]


@pytest.mark.parametrize(("build", "status", "code", "refused"), CASES)
def test_the_resolver_agrees_with_what_the_call_does(seeded_app, monkeypatch, build, status, code, refused):
    seed, person, patch = build()
    if patch is not None:
        monkeypatch.setattr(*patch)
    person_id = seed["owner_id"] if person == "owner" else person
    row = _resolved(seed, person_id)
    if status is None:
        assert row is None
    else:
        assert row is not None
        assert (row.status, row.code) == (status, code)
    assert _runtime_refused(seed, person_id) is refused
