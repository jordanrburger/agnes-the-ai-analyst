from __future__ import annotations

import pytest

from app.api import semantic_models
from app.auth.session_principal import AgentPrincipal, SessionPrincipal
from app.resource_types import ResourceType

MODEL = {"id": "src/ref/orders", "slug": "orders"}


class _Repo:
    def __init__(self, packages):
        self._packages = packages

    def list_packages_for_model(self, model_id):
        return list(self._packages) if model_id == MODEL["id"] else []


def _agent(intersection):
    return AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="owner",
        owner_email="owner@example.com",
        intersection={k: frozenset(v) for k, v in intersection.items()},
    )


@pytest.fixture
def linked_to(monkeypatch):
    def _set(packages):
        monkeypatch.setattr(semantic_models, "semantic_model_repo", lambda: _Repo(packages))

    return _set


def test_agent_reads_a_model_linked_to_a_package_in_its_scope(linked_to):
    linked_to(["pkg_1"])
    agent = _agent({ResourceType.DATA_PACKAGE.value: {"pkg_1"}})
    assert semantic_models._can_read_model(agent, MODEL, None) is True


def test_agent_reads_a_model_it_holds_a_direct_grant_on(linked_to):
    linked_to([])
    agent = _agent({ResourceType.SEMANTIC_MODEL.value: {MODEL["id"]}})
    assert semantic_models._can_read_model(agent, MODEL, None) is True


def test_agent_without_either_path_reads_nothing(linked_to):
    linked_to(["pkg_1"])
    agent = _agent({ResourceType.DATA_PACKAGE.value: {"pkg_other"}})
    assert semantic_models._can_read_model(agent, MODEL, None) is False


def test_agent_with_an_empty_intersection_reads_nothing(linked_to):
    linked_to(["pkg_1"])
    assert semantic_models._can_read_model(_agent({}), MODEL, None) is False


def test_session_principal_follows_its_intersection_too(linked_to):
    linked_to(["pkg_1"])
    session = SessionPrincipal(
        session_id="s1",
        participant_user_ids=["u1"],
        participant_emails=["u1@example.com"],
        intersection={ResourceType.DATA_PACKAGE.value: frozenset({"pkg_1"})},
    )
    assert semantic_models._can_read_model(session, MODEL, None) is True
