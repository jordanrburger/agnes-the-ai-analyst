from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.workflows import readiness as ready
from src.workflows import readiness_fix as fixes
from src.workflows.agent_steps import step_reservation_bound
from src.workflows.validator import iter_steps, validate_definition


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


def test_steps_before_the_block_are_charged_what_they_spend_so_only_the_bound_counts():
    prefix = _definition([_agent("pre", budget=1), _rework(_agent("draft", budget=1), _write("publish"))], 2)
    assert _check(prefix, _snapshot("pre", "draft")) == []
    tight = _definition([_agent("pre", budget=1), _rework(_agent("draft", budget=2), _write("publish"))], 2)
    assert [c.code for c in _check(tight, _snapshot("pre", "draft"))] == ["budget_redo_unfundable"]


def test_rework_inside_a_switch_branch_is_checked():
    definition = _definition(
        [
            _agent("pre", budget=1),
            {"route": {"switch": [{"when": "$x", "do": [_rework(_agent("draft", budget=2), _write("publish"))]}]}},
        ],
        2,
    )
    assert [c.code for c in _check(definition, _snapshot("pre", "draft"))] == ["budget_redo_unfundable"]


def test_borrowed_agent_resolved_by_step_name_is_checked():
    snapshot = {"draft": {"agent_id": "a", "slug": "writer", "profile": {"run_budget_usd": 3}, "borrowed": {"x": 1}}}
    definition = _definition([_rework(_agent("draft"), _write("publish"))], 3)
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


@pytest.mark.parametrize(
    "url",
    [
        "",
        "ftp://x.example",
        "https://x.example/app",
        "javascript:alert(1)",
        "//x.example",
        "https://agnes.example:bogus",
        "https://agnes.example:99999",
        "https://agnes.example:0",
    ],
)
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


BINDINGS = {
    "writer": {"agent": "writer"},
    "boss": {"person": "boss@example.com"},
    "brief": {"artifact": "art_brief"},
}


def _draft(budget=None):
    body = {"agent": "$bindings.writer", "task": "write", "output_schema": {"text": "string"}}
    if budget is not None:
        body["budget"] = {"usd": budget}
    return body


def _publish(approval="person($bindings.boss)", text="$draft.output.text"):
    return {
        "call": "artifact.update",
        "input": {"artifact": "$bindings.brief", "markdown": text},
        "approval": approval,
    }


def _normalized(do, budget, monkeypatch):
    raw = {
        "workflow": "w",
        "goal": "g",
        "trigger": "manual",
        "bindings": BINDINGS,
        "budget": {"usd": budget},
        "do": do,
    }
    result = validate_definition(raw)
    assert result.valid, [i.public() for i in result.errors]
    return result.normalized


def _snapshot_for(definition):
    return {
        name: {"agent_id": "a", "slug": "writer", "profile": {}}
        for name, body in iter_steps(definition["do"])
        if isinstance(body, dict) and "agent" in body
    }


def _codes(definition):
    return [c.code for c in _check(definition, _snapshot_for(definition))]


def test_a_nested_sequence_inside_the_block_is_walked_to_its_approval(monkeypatch):
    nested = {"reviewable": {"do": [{"draft": _draft(0.5)}, {"publish": _publish()}]}}
    finish = {"finish": {**_draft(4), "task": "close"}}
    definition = _normalized([{"loop": {"rework": {"max_repeats": 1, "do": [nested, finish]}}}], 5, monkeypatch)
    assert _codes(definition) == []


def test_a_nested_draft_with_the_default_bound_is_red(monkeypatch):
    nested = {"reviewable": {"do": [{"draft": _draft()}, {"publish": _publish()}]}}
    definition = _normalized([{"loop": {"rework": {"max_repeats": 1, "do": [nested]}}}], 5, monkeypatch)
    assert _codes(definition) == ["budget_redo_unfundable"]


def test_a_write_with_approval_none_is_not_an_approval_boundary(monkeypatch):
    block = [
        {"prepare": _publish(approval="none", text="Preparing")},
        {"draft": _draft()},
        {"publish": _publish()},
    ]
    definition = _normalized([{"loop": {"rework": {"max_repeats": 1, "do": block}}}], 5, monkeypatch)
    assert definition["do"][0]["loop"]["rework"]["do"][0]["prepare"]["approval"] == "none"
    assert _codes(definition) == ["budget_redo_unfundable"]


def test_a_rework_used_directly_as_a_fork_branch_is_checked(monkeypatch):
    editing = {"rework": {"max_repeats": 1, "do": [{"draft": _draft()}, {"publish": _publish()}]}}
    other = {
        "confirm": {
            "do": [
                {
                    "note": {
                        "agent": "$bindings.writer",
                        "task": "n",
                        "output_schema": {"t": "string"},
                        "budget": {"usd": 0.1},
                    }
                }
            ]
        }
    }
    definition = _normalized([{"parallel": {"fork": {"editing": editing, "other": other["confirm"]}}}], 5, monkeypatch)
    assert _codes(definition) == ["budget_redo_unfundable"]


def test_an_approval_in_a_fork_branch_before_the_agent_ends_the_first_round(monkeypatch):
    review = {
        "fork": {
            "early": {"do": [{"early_note": _publish(text="Early note")}]},
            "other": {"do": [{"plain": _publish(approval="none", text="Plain")}]},
        }
    }
    block = [{"review": review}, {"draft": _draft()}, {"publish": _publish()}]
    definition = _normalized([{"loop": {"rework": {"max_repeats": 1, "do": block}}}], 5, monkeypatch)
    assert _codes(definition) == []


@pytest.mark.parametrize(
    ("do", "status"),
    [
        ([{"read": {"call": "agnes.query", "input": {"sql": "SELECT 1"}}}], "ok"),
        ([_agent("draft")], "red"),
        ([{"ask": {"call": "phone.call", "input": {}}}], "red"),
        ([{"sub": {"workflow": "wf-2"}}], "red"),
        ([{"post": {"call": "slack.post_message", "input": {}, "approval": "agent($bindings.judge)"}}], "red"),
    ],
)
def test_the_dollar_cap_is_required_only_when_a_step_can_spend_money(do, status):
    run = ready._Run("wf-1", datetime.now(UTC))
    ready._budget_check(run, {"workflow": "w", "do": do})
    assert [(c.code, c.status) for c in run.checks] == [
        ("budget_cap_missing" if status == "red" else "budget_cap_not_needed", status)
    ]
