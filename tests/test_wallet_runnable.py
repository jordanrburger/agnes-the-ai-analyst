from __future__ import annotations

import pytest

from src.wallet import runnable
from src.wallet.mandates import MandateRefused, _check_agent_runnable

CASES = [
    ("a1", {"id": "a1", "deleted_at": None}, True, "ok"),
    ("a1", {"id": "a1", "deleted_at": None}, False, "chat_access_denied"),
    ("a1", {"id": "a1", "deleted_at": "2026-10-01"}, True, "agent_not_runnable"),
    ("my-slug", {"id": "a1", "deleted_at": None}, True, "agent_not_runnable"),
    ("a1", None, True, "agent_not_runnable"),
]


class _Agents:
    def __init__(self, agent):
        self._agent = agent

    def get_runnable_by_slug(self, user_id, slug):
        return self._agent


@pytest.fixture
def stub(monkeypatch):
    def install(agent, chat):
        monkeypatch.setattr("src.repositories.agents_repo", lambda: _Agents(agent))
        monkeypatch.setattr("app.auth.access.can_access", lambda user_id, resource_type, resource_id: chat)

    return install


@pytest.mark.parametrize(("agent_id", "agent", "chat", "expected"), CASES)
def test_can_run_agent_is_exactly_the_mandate_creation_check(stub, agent_id, agent, chat, expected):
    stub(agent, chat)
    if expected == "ok":
        _check_agent_runnable({"id": "u1"}, agent_id)
    else:
        with pytest.raises(MandateRefused) as exc:
            _check_agent_runnable({"id": "u1"}, agent_id)
        assert exc.value.code == expected
    assert runnable.can_run_agent("u1", agent_id) is (expected == "ok")


def test_the_two_halves_report_their_own_failure(stub):
    stub({"id": "a1", "deleted_at": None}, False)
    assert runnable.agent_runnable("u1", "a1") is True
    assert runnable.chat_allowed("u1") is False
