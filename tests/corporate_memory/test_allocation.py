import math

import pytest

from src.corporate_memory.allocation import (
    AGENT,
    ORGANISATION,
    PERSONAL,
    REPOSITORY,
    RulesBudget,
    allocate,
    greedy,
)


def _items(prefix: str, n: int, cost: int = 100) -> list[dict]:
    return [{"id": f"{prefix}{i}", "cost": cost} for i in range(n)]


def _cost(entry: dict) -> int:
    return entry["cost"]


def _spent(picks: dict[str, list[dict]]) -> dict[str, int]:
    return {scope: sum(_cost(e) for e in entries) for scope, entries in picks.items()}


def test_each_scope_gets_its_share_when_all_are_over_budget():
    picks = allocate(
        RulesBudget.default(),
        {ORGANISATION: _items("o", 200), PERSONAL: _items("p", 200), AGENT: _items("a", 200)},
        _cost,
    )
    assert _spent(picks) == {ORGANISATION: 6000, PERSONAL: 6000, AGENT: 3000}


def test_unused_share_flows_to_the_others():
    picks = allocate(RulesBudget.default(), {ORGANISATION: _items("o", 200), AGENT: _items("a", 5)}, _cost)
    assert _spent(picks) == {ORGANISATION: 14500, PERSONAL: 0, AGENT: 500}


def test_repository_notes_take_their_part_of_the_personal_share_and_typed_notes_keep_the_rest():
    ranked = {ORGANISATION: _items("o", 200), PERSONAL: _items("p", 200), AGENT: _items("a", 200)}
    picks = allocate(RulesBudget.default(), {**ranked, REPOSITORY: _items("r", 200)}, _cost)
    assert _spent(picks) == {ORGANISATION: 6000, PERSONAL: 3000, AGENT: 3000, REPOSITORY: 3000}
    few_typed = allocate(RulesBudget.default(), {**ranked, PERSONAL: _items("p", 2), REPOSITORY: _items("r", 200)}, _cost)
    assert _spent(few_typed)[PERSONAL] == 200 and _spent(few_typed)[REPOSITORY] == 5800
    no_repository = allocate(RulesBudget.default(), {**ranked, REPOSITORY: []}, _cost)
    assert _spent(no_repository) == {ORGANISATION: 6000, PERSONAL: 6000, AGENT: 3000}


def test_one_scope_equals_one_greedy_pass():
    ranked = [{"id": str(i), "cost": c} for i, c in enumerate([4000, 9000, 3000, 2500, 700, 1200, 90])]
    picks = allocate(RulesBudget.default(), {ORGANISATION: ranked}, _cost)
    assert picks[ORGANISATION] == greedy(ranked, _cost, 15000)


@pytest.mark.parametrize(
    "raw",
    [
        {"rules_budget_tokens": -5},
        {"rules_budget_tokens": "abc"},
        {"rules_budget_tokens": float("nan")},
        {"rules_budget_tokens": 1e12},
        {"rules_budget_tokens": True},
        {"rules_budget_tokens": 10**400, "rules_share_agent": 10**400},
        {"rules_share_organisation": 0, "rules_share_personal": 0, "rules_share_agent": 0},
        {"rules_share_organisation": 0.9, "rules_share_personal": 0.9, "rules_share_agent": 0.9},
        {"rules_share_organisation": -1, "rules_share_personal": math.inf, "rules_share_agent": "x"},
        None,
    ],
)
def test_mistyped_settings_never_exceed_the_budget(raw):
    budget = RulesBudget.from_settings(raw)
    picks = allocate(
        budget,
        {ORGANISATION: _items("o", 3000, 37), PERSONAL: _items("p", 3000, 41), AGENT: _items("a", 3000, 43)},
        _cost,
    )
    assert 0 <= sum(_spent(picks).values()) <= budget.total
    assert math.isclose(budget.organisation + budget.personal + budget.agent, 1.0)
