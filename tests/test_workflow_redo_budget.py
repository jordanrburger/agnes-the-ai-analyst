from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.workflows import readiness as ready
from src.workflows import readiness_fix as fixes
from src.workflows.agent_steps import step_reservation_bound


def _agent(name, budget=None, approval=False):
    body = {"agent": "writer", "task": "t", "input": {}, "output_schema": {"text": "string"}}
    if budget is not None:
        body["budget"] = {"usd": budget}
    if approval:
        body["approval"] = "person($bindings.boss)"
    return {name: body}


def _write(name):
    return {name: {"action": "artifact.update", "input": {}, "approval": "person($bindings.boss)"}}


def _definition(do, budget):
    return {"workflow": "w", "budget": {"usd": budget}, "do": do}


def _snapshot(*names, profile=None):
    return {n: {"agent_id": "a", "slug": "writer", "profile": profile or {}} for n in names}


def _check(definition, snapshot):
    run = ready._Run("wf-1", datetime.now(UTC))
    ready._redo_budget_checks(run, definition, snapshot)
    return run.checks


def _rework(*steps, repeats=2):
    return {"loop": {"rework": {"max_repeats": repeats, "do": list(steps)}}}


def test_cfo_case_default_bound_with_budget_five_is_red():
    definition = _definition([_rework(_agent("draft"), _write("publish"))], 5)
    checks = _check(definition, _snapshot("draft"))
    assert [c.code for c in checks] == ["budget_redo_unfundable"]
    assert checks[0].status == "red" and "5 USD" in checks[0].message and "draft" in checks[0].message
    assert checks[0].path == "do.loop.rework"


def test_step_budget_makes_the_same_workflow_fundable():
    definition = _definition([_rework(_agent("draft", budget=0.5), _write("publish"))], 5)
    assert _check(definition, _snapshot("draft")) == []


def test_max_repeats_does_not_change_the_minimal_claim():
    low = _definition([_rework(_agent("draft", budget=0.5), _write("publish"), repeats=1)], 1)
    high = _definition([_rework(_agent("draft", budget=0.5), _write("publish"), repeats=3)], 1)
    assert _check(low, _snapshot("draft")) == [] == _check(high, _snapshot("draft"))


def test_unconditional_prefix_is_counted_and_optional_branch_is_not():
    prefix = _definition([_agent("pre", budget=1), _rework(_agent("draft", budget=1), _write("publish"))], 2)
    assert [c.code for c in _check(prefix, _snapshot("pre", "draft"))] == ["budget_redo_unfundable"]
    branch = _definition(
        [
            {"route": {"switch": [{"when": "$x", "do": [_agent("expensive", budget=4)]}, {"default": "end"}]}},
            _rework(_agent("draft", budget=1), _write("publish")),
        ],
        2,
    )
    assert _check(branch, _snapshot("expensive", "draft")) == []


def test_rework_inside_a_switch_branch_counts_steps_before_the_switch():
    definition = _definition(
        [
            _agent("pre", budget=1),
            {"route": {"switch": [{"when": "$x", "do": [_rework(_agent("draft", budget=1), _write("publish"))]}]}},
        ],
        2,
    )
    assert [c.code for c in _check(definition, _snapshot("pre", "draft"))] == ["budget_redo_unfundable"]


def test_borrowed_agent_resolved_by_step_name_is_checked():
    snapshot = {"draft": {"agent_id": "a", "slug": "writer", "profile": {"run_budget_usd": 3}, "borrowed": {"x": 1}}}
    definition = _definition([_rework(_agent("draft"), _write("publish"))], 5)
    assert [c.code for c in _check(definition, snapshot)] == ["budget_redo_unfundable"]


def test_unresolved_agent_skips_the_check_without_crashing():
    definition = _definition([_rework(_agent("draft"), _write("publish"))], 5)
    assert _check(definition, {}) == []


def test_missing_or_bad_budget_skips_the_check():
    definition = {"workflow": "w", "do": [_rework(_agent("draft"), _write("publish"))]}
    assert _check(definition, _snapshot("draft")) == []


def test_the_bound_function_matches_each_input():
    ceiling = Decimal(50)
    assert step_reservation_bound(None, None, ceiling) == Decimal(5)
    assert step_reservation_bound(None, None, Decimal(2)) == Decimal(2)
    assert step_reservation_bound(3, 0.5, ceiling) == Decimal("0.5")
    assert step_reservation_bound(1, 2, ceiling) == Decimal(1)
    assert step_reservation_bound(100, None, ceiling) == Decimal(50)


@pytest.mark.parametrize("url", ["", "ftp://x.example", "https://x.example/app", "javascript:alert(1)", "//x.example"])
def test_a_bad_public_address_gives_no_fix_url(monkeypatch, url):
    monkeypatch.setattr("app.instance_config.get_public_url", lambda: url)
    assert fixes.absolute_url("/admin/server-config") == ""


def test_a_good_public_address_gives_an_absolute_url(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_public_url", lambda: "https://agnes.example.com/")
    assert fixes.absolute_url("/admin/server-config") == "https://agnes.example.com/admin/server-config"
    assert fixes.absolute_url(None) == ""


def test_a_link_hidden_from_the_caller_gets_no_fix_url(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_public_url", lambda: "https://agnes.example.com")
    fix = fixes.default_fix("budget_cap_missing", "wf-1")
    check = ready.Check("budget_cap_missing", "red", "local", "m", fix=fix)
    assert check.public(manage=True)["fix_url"] == "https://agnes.example.com/workflows/wf-1?designer=1"
    hidden = check.public(manage=False)
    assert hidden["fix_link"] is None and hidden["fix_url"] == ""
    assert ready.Check("x", "ok", "local", "m").public()["fix_url"] == ""
