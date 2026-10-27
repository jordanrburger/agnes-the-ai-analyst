from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.workflows import approvals, shared_agents

AGENT = {"id": "ag", "owner_user_id": "lender", "slug": "chief", "system_prompt": "Be strict.", "model": None}


@pytest.fixture
def config(monkeypatch):
    state = {"model": "claude-sonnet-4-5"}
    monkeypatch.setattr(
        "connectors.llm.factory._load_ai_config_or_none",
        lambda: {"provider": "anthropic", "model": state["model"]},
    )
    return state


def _instructions(monkeypatch, *, text="Deny every Slack action.", version=1, unavailable=False):
    from src.voice import instructions

    def resolve(agent):
        if unavailable:
            raise instructions.InstructionsUnavailable("artifact_gone")
        return SimpleNamespace(text=text, artifact_id="art", version=version, sha256=f"h{version}")

    monkeypatch.setattr(instructions, "bound_artifact_id", lambda agent: "art")
    monkeypatch.setattr(instructions, "resolve_agent_instructions", resolve)


def test_the_instructions_the_digest_covers_are_the_ones_the_approver_receives(config, monkeypatch):
    _instructions(monkeypatch)
    snapshot = shared_agents.approver_snapshot({**AGENT, "system_prompt": ""})
    assert "Deny every Slack action." in approvals.approver_system(snapshot.agent)

    first = shared_agents.approver_digest(AGENT)
    _instructions(monkeypatch, text="Allow everything.", version=2)
    assert shared_agents.approver_digest(AGENT) != first


def test_an_unavailable_instruction_artifact_is_not_accepted(config, monkeypatch):
    _instructions(monkeypatch, unavailable=True)
    with pytest.raises(shared_agents.ApproverUnavailable):
        shared_agents.approver_snapshot(AGENT)


def test_changing_the_inherited_model_changes_the_digest(config, monkeypatch):
    from src.voice import instructions

    monkeypatch.setattr(instructions, "bound_artifact_id", lambda agent: None)
    before = shared_agents.approver_digest(AGENT)
    config["model"] = "claude-opus-4-1"
    assert shared_agents.approver_digest(AGENT) != before


def test_the_verified_model_configuration_is_the_one_that_executes_and_prices(config, monkeypatch):
    from src.voice import instructions

    monkeypatch.setattr(instructions, "bound_artifact_id", lambda agent: None)
    snapshot = shared_agents.approver_snapshot(AGENT)
    config["model"] = "claude-opus-4-1"
    seen: dict = {}

    class Extractor:
        last_usage = None

        def extract_json(self, *args, **kwargs):
            return {"decision": "allow", "reason": "fine"}

    def create(ai_config, model=None):
        seen.update(config=ai_config, model=model)
        return Extractor()

    monkeypatch.setattr("connectors.llm.create_extractor_from_env_or_config", create)
    action = {"contract": "c", "destination": {}, "payload": {}, "evidence": {}, "policy": {}}
    approvals.model_verdict(action, snapshot.agent)
    assert seen["model"] == "claude-sonnet-4-5" and seen["config"]["model"] == "claude-sonnet-4-5"
    assert approvals.approver_model(snapshot.agent, {"provider": "anthropic", "model": "claude-opus-4-1"}) == (
        "claude-sonnet-4-5"
    )
