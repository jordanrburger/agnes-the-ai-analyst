from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.workflows import shared_agents

AGENT = {"id": "ag", "owner_user_id": "lender", "slug": "chief", "name": "Chief", "system_prompt": "Be strict."}


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.setattr("connectors.llm.factory._load_ai_config_or_none", lambda: {"provider": "Anthropic"})
    monkeypatch.setattr(
        "src.repositories.agent_action_policy_repo", lambda: SimpleNamespace(policy_for_agent=lambda i: {"t": {}})
    )
    monkeypatch.setattr("src.repositories.agent_execution_profiles_repo", lambda: SimpleNamespace(get=lambda i: None))


def _artifact(monkeypatch, *, level: str, text: str = "Deny every Slack action.", unavailable: bool = False):
    from src.voice import instructions

    def resolve(agent):
        if unavailable:
            raise instructions.InstructionsUnavailable("artifact_gone")
        return SimpleNamespace(text=text, artifact_id="art", version=1, sha256="h")

    monkeypatch.setattr(instructions, "bound_artifact_id", lambda agent: "art")
    monkeypatch.setattr(instructions, "_load_artifact", lambda artifact_id: {"id": "art"})
    monkeypatch.setattr(instructions, "resolve_agent_instructions", resolve)
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: level)


def test_the_spec_carries_the_resolved_instructions_and_is_refused_when_they_may_not_be_handed_out(
    isolated, monkeypatch
):
    _artifact(monkeypatch, level="manage")
    spec = shared_agents.build_spec(AGENT, "lender")
    assert spec.instructions == "Deny every Slack action." and spec.provider == "anthropic" and spec.policy == {"t": {}}
    assert spec.base_id("borrower", "wf-1") != spec.base_id("borrower", "wf-2")
    assert spec.base_id("borrower", "wf-1") != spec.base_id("someone-else", "wf-1")

    _artifact(monkeypatch, level="read")
    with pytest.raises(shared_agents.SpecRefused, match="hand it out"):
        shared_agents.build_spec(AGENT, "lender")

    _artifact(monkeypatch, level="manage", unavailable=True)
    with pytest.raises(shared_agents.SpecRefused, match="unavailable"):
        shared_agents.build_spec(AGENT, "lender")


def test_a_different_instruction_text_is_a_different_spec(isolated, monkeypatch):
    _artifact(monkeypatch, level="manage", text="one")
    first = shared_agents.build_spec(AGENT, "lender")
    _artifact(monkeypatch, level="manage", text="two")
    assert shared_agents.build_spec(AGENT, "lender").digest != first.digest
