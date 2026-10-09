from __future__ import annotations

import uuid

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from app.auth import admin_gate
from app.auth.run_identity import (
    DOCKER_BROKER,
    KAI_ENGINE,
    NATIVE_FOUNDATION,
    AgentRunIdentityError,
    RunShape,
    diagnostic_authority,
    run_shape,
)
from src.db import SYSTEM_ADMIN_GROUP
from src.repositories import agents_repo, user_group_members_repo, user_groups_repo, users_repo


def _agent(owner_id: str, **modes) -> dict:
    agent_id = str(uuid.uuid4())
    kwargs = dict(
        id=agent_id,
        owner_user_id=owner_id,
        name="Identity Agent",
        slug=f"identity-{uuid.uuid4().hex[:8]}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    kwargs.update(modes)
    agents_repo().create(**kwargs)
    return agents_repo().get_by_id(agent_id)


def _admin_owner() -> str:
    owner_id = f"adm_{uuid.uuid4().hex[:8]}"
    users_repo().create(id=owner_id, email=f"{owner_id}@test.com", name="Admin Owner")
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member(owner_id, admin_group["id"], source="system_seed")
    return owner_id


def test_a_passthrough_agent_driven_by_its_owner_has_no_agent_session():
    agent = {"id": "a", "owner_user_id": "u1"} | {
        f"{axis}_mode": "all" for axis in ("tables", "plugins", "connections", "memory")
    }
    assert run_shape(agent, "u1", KAI_ENGINE) == RunShape(agent_session=False, admin_gate_closed=False)


@pytest.mark.parametrize("axis", ["tables", "plugins", "connections", "memory"])
def test_an_agent_narrowing_any_axis_runs_as_an_agent_session(axis):
    agent = {"id": "a", "owner_user_id": "u1"} | {
        f"{name}_mode": "selected" if name == axis else "all" for name in ("tables", "plugins", "connections", "memory")
    }
    assert run_shape(agent, "u1", KAI_ENGINE).agent_session is True


def test_somebody_other_than_the_owner_runs_as_an_agent_session():
    agent = {"id": "a", "owner_user_id": "u1"} | {
        f"{axis}_mode": "all" for axis in ("tables", "plugins", "connections", "memory")
    }
    assert run_shape(agent, "u2", KAI_ENGINE).agent_session is True


def test_no_agent_is_never_an_agent_session():
    assert run_shape(None, "u1", KAI_ENGINE).agent_session is False


@pytest.mark.parametrize(
    ("transport", "closed"), [(KAI_ENGINE, False), (DOCKER_BROKER, True), (NATIVE_FOUNDATION, True)]
)
def test_the_admin_gate_follows_the_transport(transport, closed):
    assert run_shape(None, "u1", transport).admin_gate_closed is closed


def test_an_unknown_transport_is_refused():
    with pytest.raises(KeyError):
        run_shape(None, "u1", "carrier_pigeon")


def test_an_isolated_gate_state_does_not_leak_to_the_caller():
    token = admin_gate.close_for_request("u1")
    try:
        assert admin_gate.is_admin_closed_subject("u1") is True
        assert admin_gate.run_with_gate_state(None, lambda: admin_gate.is_admin_closed_subject("u1")) is False
        assert admin_gate.is_admin_closed_subject("u1") is True
    finally:
        admin_gate.reset_for_request(token)
    assert admin_gate.is_admin_closed_subject("u1") is False


def test_an_isolated_gate_state_is_restored_when_the_computation_raises():
    def boom() -> None:
        assert admin_gate.is_admin_closed_subject("u1") is True
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        admin_gate.run_with_gate_state("u1", boom)
    assert admin_gate.is_admin_closed_subject("u1") is False


def test_an_admin_owner_of_a_passthrough_default_agent_keeps_the_admin_authority(seeded_app):
    owner_id = _admin_owner()
    agent = _agent(owner_id, is_default=True)
    authority = diagnostic_authority(agent, owner_id, run_shape(agent, owner_id, KAI_ENGINE))
    assert authority.is_admin is True and authority.restricted is False


def test_inspecting_your_own_agent_while_your_request_is_gate_closed_still_answers_for_the_run(seeded_app):
    owner_id = _admin_owner()
    agent = _agent(owner_id, is_default=True)
    token = admin_gate.close_for_request(owner_id)
    try:
        authority = diagnostic_authority(agent, owner_id, run_shape(agent, owner_id, KAI_ENGINE))
        assert authority.is_admin is True
        assert admin_gate.is_admin_closed_subject(owner_id) is True
    finally:
        admin_gate.reset_for_request(token)


def test_the_gate_closed_shape_hides_the_admin_authority_without_closing_the_callers_own_gate(seeded_app):
    owner_id = _admin_owner()
    agent = _agent(owner_id, is_default=True)
    shape = RunShape(agent_session=False, admin_gate_closed=True)
    authority = diagnostic_authority(agent, owner_id, shape)
    assert authority.is_admin is False
    assert admin_gate.is_admin_closed_subject(owner_id) is False


def test_an_admin_owner_of_a_narrowed_default_agent_is_restricted(seeded_app):
    owner_id = _admin_owner()
    agent = _agent(owner_id, is_default=True, connections_mode="selected")
    authority = diagnostic_authority(agent, owner_id, run_shape(agent, owner_id, KAI_ENGINE))
    assert authority.is_admin is False and authority.restricted is True


def test_an_admin_owner_of_a_non_default_agent_is_restricted(seeded_app):
    owner_id = _admin_owner()
    agent = _agent(owner_id)
    authority = diagnostic_authority(agent, owner_id, run_shape(agent, owner_id, KAI_ENGINE))
    assert authority.is_admin is False and authority.restricted is True and authority.agent_id == agent["id"]


def test_a_colleague_runs_on_the_owners_authority_and_is_the_driver(seeded_app):
    owner_id = _admin_owner()
    agent = _agent(owner_id, is_default=True)
    authority = diagnostic_authority(agent, "analyst1", run_shape(agent, "analyst1", KAI_ENGINE))
    assert authority.user_id == owner_id
    assert authority.is_admin is False and authority.restricted is True
    assert authority.driven_by_non_owner is True and authority.driver_user_id == "analyst1"


def test_a_deactivated_owner_has_no_authority_to_lend(seeded_app):
    owner_id = _admin_owner()
    agent = _agent(owner_id)
    users_repo().update(owner_id, active=False)
    with pytest.raises(AgentRunIdentityError) as raised:
        diagnostic_authority(agent, "analyst1", run_shape(agent, "analyst1", KAI_ENGINE))
    assert raised.value.code == "agent_owner_deactivated"


def test_a_missing_owner_is_agent_not_found(seeded_app):
    agent = {"id": str(uuid.uuid4()), "owner_user_id": "nobody"}
    with pytest.raises(AgentRunIdentityError) as raised:
        diagnostic_authority(agent, "analyst1", RunShape(agent_session=True, admin_gate_closed=False))
    assert raised.value.code == "agent_not_found"
