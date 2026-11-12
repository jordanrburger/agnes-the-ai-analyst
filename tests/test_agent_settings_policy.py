from __future__ import annotations

import pytest

from app.api import agent_settings_policy as policy


@pytest.fixture(autouse=True)
def plain_tool_names(monkeypatch):
    monkeypatch.setattr(policy, "tool_name", lambda tool_id: tool_id)


def test_card_shows_every_limit_a_change_removes_or_loosens():
    old = {"send": {"to": {"fixed": "a@x"}, "kind": {"allowed": ["x", "y"]}, "n": {"allowed": [1, 2]}}}
    new = {"send": {"kind": {"allowed": ["x", "y", "z"]}, "n": {"allowed": [1]}}}
    row = policy.policy_row("Allowed actions", old, new)
    removed = row["removed"]
    assert len(removed) == 2
    assert any("kind" in line and "loosened" in line for line in removed)
    assert any("to" in line and "a@x" in line and "removed" in line for line in removed)
    assert all(line.startswith("send") for line in removed)
    assert len(row["added"]) == 1 and row["added"][0].startswith("send")


def test_a_monthly_token_cap_of_zero_is_a_cap_that_blocks_runs():
    from app.api.agent_settings_fields import SETTINGS, _token_cap_raised, _token_cap_show

    assert _token_cap_show(None) == "no cap"
    assert "blocked" in _token_cap_show(0) and _token_cap_show(0).startswith("0 tokens")
    assert _token_cap_show(1000) == "1,000 tokens a month"
    assert _token_cap_raised(5000, 0) is True
    assert _token_cap_raised(None, 0) is True
    assert _token_cap_raised(0, 1000) is False
    read = SETTINGS["token_budget_monthly"].read
    assert read({"token_budget_monthly": 0}) == 0
    assert read({"token_budget_monthly": None}) is None


def test_card_stays_quiet_when_limits_only_tighten():
    old = {"send": {"kind": {"allowed": ["x", "y"]}}}
    new = {"send": {"kind": {"fixed": "x"}}}
    assert policy.policy_row("Allowed actions", old, new)["removed"] == []


def test_arguments_offer_only_values_the_validator_accepts():
    schema = {"properties": {"mode": {"enum": ["fast", None, {"a": 1}, 3]}, "bad": {"enum": [None], "type": "string"}}}
    assert policy._arguments(schema) == {"mode": ["fast", 3]}


def test_swapping_a_limit_for_a_lookalike_value_counts_as_loosened():
    old = {"send": {"flag": {"allowed": [1]}}}
    new = {"send": {"flag": {"allowed": [True]}}}
    removed = policy.policy_row("Allowed actions", old, new)["removed"]
    assert len(removed) == 1 and "flag" in removed[0] and "loosened" in removed[0]
