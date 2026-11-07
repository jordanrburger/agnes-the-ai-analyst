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
    assert row["removed"] == ["send: limit kind one of x, y loosened", "send: limit to = a@x removed"]
    assert row["added"] == ["send (kind one of x, y, z; n one of 1)"]


def test_card_stays_quiet_when_limits_only_tighten():
    old = {"send": {"kind": {"allowed": ["x", "y"]}}}
    new = {"send": {"kind": {"fixed": "x"}}}
    assert policy.policy_row("Allowed actions", old, new)["removed"] == []


def test_arguments_offer_only_values_the_validator_accepts():
    schema = {"properties": {"mode": {"enum": ["fast", None, {"a": 1}, 3]}, "bad": {"enum": [None], "type": "string"}}}
    assert policy._arguments(schema) == {"mode": ["fast", 3], "bad": "string"}


def test_swapping_a_limit_for_a_lookalike_value_counts_as_loosened():
    old = {"send": {"flag": {"allowed": [1]}}}
    new = {"send": {"flag": {"allowed": [True]}}}
    assert policy.policy_row("Allowed actions", old, new)["removed"] == ["send: limit flag one of 1 loosened"]
