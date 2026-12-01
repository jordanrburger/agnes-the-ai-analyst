from __future__ import annotations

from pathlib import Path

import pytest

from src.workflows.canonical import parse_definition_text
from src.workflows.changes import step_changes
from src.workflows.edits import apply_edits, case_lists, scope_at, scopes_at
from src.workflows.validator import validate_definition

FIXTURE = Path(__file__).parent / "fixtures" / "workflows" / "linear_watch.yaml"


def _base() -> dict:
    return validate_definition(parse_definition_text(FIXTURE.read_text(encoding="utf-8"))).normalized


def _root(after: str | None = None) -> dict:
    return {"list": {"owner": None, "part": "do"}, "after": after}


def _names(items: list) -> list[str]:
    return [next(iter(item)) for item in items]


def _notify(d: dict) -> dict:
    return d["do"][3]["route"]["switch"][0]["do"][0]["notify"]


def _applied(results: list[dict]) -> list[bool]:
    return [r["applied"] for r in results]


def test_the_four_everyday_changes_apply_and_validate():
    base = _base()
    ops = [
        {"op": "set", "step": "assess", "field": "title", "value": "Judge the comments"},
        {"op": "set_binding", "name": "ops", "value": {"slack_channel": "#ops-alerts"}},
        {"op": "set", "step": "notify", "field": "input.channel", "value": "$bindings.ops"},
        {"op": "set", "step": None, "field": "budget.usd", "value": 5},
        {"op": "set", "step": "assess", "field": "budget.usd", "value": 2},
    ]
    edited, results = apply_edits(base, ops)
    assert _applied(results) == [True] * 5 and base["do"][1]["assess"].get("title") is None
    checked = validate_definition(edited)
    assert checked.valid, [i.public() for i in checked.errors]
    assert checked.normalized["do"][1]["assess"]["title"] == "Judge the comments"
    assert _notify(checked.normalized)["input"]["channel"] == "$bindings.ops"
    assert [w.code for w in checked.warnings if w.code == "binding_unused"] == ["binding_unused"]
    changes = step_changes(base, checked.normalized)
    assert {c["name"]: c["change"] for c in changes["steps"]} == {"assess": "changed", "notify": "changed"}
    assert changes["other"] == ["bindings", "budget"]

    unguarded = _base()
    _notify(unguarded).pop("approval")
    assert not validate_definition(unguarded).valid
    fixed, results = apply_edits(
        unguarded, [{"op": "set", "step": "notify", "field": "approval", "value": "person($bindings.lead)"}]
    )
    assert _applied(results) == [True] and validate_definition(fixed).valid


def test_insert_names_a_step_from_its_title_and_starts_it_empty():
    ops = [
        {"op": "insert", "slot": _root("assess"), "kind": "agent", "title": "Draft summary"},
        {"op": "insert", "slot": _root("assess"), "kind": "agent", "title": "Draft  summary!"},
        {"op": "insert", "slot": _root(None), "kind": "call"},
        {"op": "insert", "slot": _root(None), "kind": "human", "name": "check_it"},
        {"op": "insert", "slot": _root(None), "kind": "human", "name": "check_it"},
        {"op": "insert", "slot": _root(None), "kind": "do", "title": "Řešení 2"},
        {"op": "insert", "slot": _root(None), "kind": "rework", "title": "Rework"},
    ]
    edited, results = apply_edits(_base(), ops)
    assert [r.get("name") for r in results] == [
        "draft_summary",
        "draft_summary_2",
        "action",
        "check_it",
        None,
        "reseni_2",
        "rework_2",
    ]
    assert results[4] == {"index": 4, "applied": False, "reason": "the name check_it is taken"}
    assert _names(edited["do"])[:7] == [
        "rework_2",
        "reseni_2",
        "check_it",
        "action",
        "read",
        "assess",
        "draft_summary_2",
    ]
    assert edited["do"][7]["draft_summary"] == {"title": "Draft summary", "agent": "", "task": ""}
    errors = {(i.path, i.code) for i in validate_definition(edited).errors}
    assert ("do[7].draft_summary.agent", "schema") in errors and ("do[7].draft_summary.task", "schema") in errors

    filled, results = apply_edits(
        _base(),
        [
            *ops[:1],
            {"op": "set", "step": "draft_summary", "field": "agent", "value": "$bindings.reviewer"},
            {"op": "set", "step": "draft_summary", "field": "task", "value": "Summarise $assess.output.quotes"},
            {"op": "set", "step": "draft_summary", "field": "output_schema", "value": {"summary": "string"}},
        ],
    )
    assert _applied(results) == [True] * 4 and validate_definition(filled).valid


def test_a_picked_step_name_leaves_the_names_a_binding_takes_first_free():
    ops = [
        {"op": "insert", "slot": _root(None), "kind": "human"},
        {"op": "insert", "slot": _root(None), "kind": "agent"},
        {"op": "insert", "slot": _root(None), "kind": "agent", "title": "Person"},
        {"op": "insert", "slot": _root(None), "kind": "human", "name": "email"},
        {"op": "set_binding", "name": "person", "value": {"person": "ada@example.com"}},
        {"op": "set", "step": "person_step", "field": "human", "value": "$bindings.person"},
        {"op": "set", "step": "person_step", "field": "task", "value": "Check it"},
    ]
    edited, results = apply_edits(_base(), ops)
    assert [r.get("name") for r in results[:4]] == ["person_step", "agent_step", "person_2", "email"]
    codes = {(i.path, i.code) for i in validate_definition(edited).errors}
    assert not any(code == "reserved_step_name" for _, code in codes) and not any("person_step" in p for p, _ in codes)


def test_move_delete_and_the_default_list_of_a_decision():
    ops = [
        {"op": "insert", "slot": {"list": {"owner": "route", "part": "default"}, "after": None}, "kind": "human"},
        {"op": "move", "step": "dedupe", "slot": {"list": {"owner": "route", "part": "case:0"}, "after": None}},
        {"op": "move", "step": "route", "slot": {"list": {"owner": "route", "part": "case:0"}, "after": None}},
        {"op": "move", "step": "read", "slot": _root("read")},
        {"op": "move", "step": "read", "slot": _root("ghost")},
    ]
    edited, results = apply_edits(_base(), ops)
    assert _applied(results) == [True, True, False, False, False]
    assert results[2]["reason"] == "a step cannot move into itself"
    assert results[3]["reason"] == "a step cannot be placed after itself"
    assert results[4]["reason"] == "the step ghost is not in that list"
    route = edited["do"][2]["route"]["switch"]
    assert _names(route[0]["do"]) == ["dedupe", "notify"] and _names(route[1]["default"]) == ["person_step"]

    back, results = apply_edits(edited, [{"op": "delete", "step": "person_step"}])
    assert _applied(results) == [True] and back["do"][2]["route"]["switch"][1] == {"default": "end"}
    emptied, results = apply_edits(edited, [{"op": "delete", "step": "route"}])
    assert _applied(results) == [True] and _names(emptied["do"]) == ["read", "assess"]
    _, results = apply_edits(emptied, [{"op": "delete", "step": "notify"}])
    assert results == [{"index": 0, "applied": False, "reason": "there is no step named notify"}]


def test_cases_and_branches():
    ops = [
        {"op": "add_case", "step": "route", "when": "$assess.output.severity == 'high'"},
        {"op": "add_case", "step": "route", "at": 5},
        {"op": "remove_case", "step": "route", "index": 0},
        {"op": "insert", "slot": _root("assess"), "kind": "fork", "name": "both"},
        {"op": "add_branch", "step": "both", "branch": "left"},
        {"op": "add_branch", "step": "both", "branch": "right", "kind": "agent"},
        {"op": "add_branch", "step": "both", "branch": "read"},
        {"op": "insert", "slot": {"list": {"owner": "left", "part": "do"}, "after": None}, "kind": "call"},
        {"op": "remove_branch", "step": "both", "branch": "right"},
        {"op": "add_case", "step": "both"},
    ]
    edited, results = apply_edits(_base(), ops)
    assert _applied(results) == [True, False, True, True, True, True, False, True, True, False]
    assert results[1]["reason"] == "a new case goes at a position from 0 to 2"
    assert results[6]["reason"] == "the name read is taken"
    assert results[9]["reason"] == "the step both is not a decision"
    switch = edited["do"][4]["route"]["switch"]
    assert switch == [{"when": "$assess.output.severity == 'high'", "do": []}, {"default": "end"}]
    assert edited["do"][2]["both"] == {"fork": {"left": {"do": [{"action": {"call": ""}}]}}}


def test_set_refuses_structure_and_clears_keys():
    ops = [
        {"op": "set", "step": "route", "field": "switch.0.do", "value": []},
        {"op": "set", "step": None, "field": "do", "value": []},
        {"op": "set", "step": "route", "field": "switch.0.when", "value": "true"},
        {"op": "set", "step": "assess", "field": "sandbox.network", "value": None},
        {"op": "set", "step": "assess", "field": "task.text", "value": "x"},
        {"op": "remove_binding", "name": "ghost"},
        {"op": "remove_binding", "name": "project"},
        {"op": "rename", "step": "read"},
    ]
    edited, results = apply_edits(_base(), ops)
    assert _applied(results) == [False, False, True, True, False, False, True, False]
    assert results[0]["reason"] == "the steps of a step are changed with insert, move and delete"
    assert results[4]["reason"] == "task is not an object"
    assert results[7]["reason"] == "unknown operation 'rename'"
    assert "sandbox" not in edited["do"][1]["assess"] and "project" not in edited["bindings"]
    assert edited["do"][3]["route"]["switch"][0]["when"] == "true"


def test_set_never_clears_the_key_that_says_what_a_step_does():
    kept = "a step keeps the key that says what it does; pick a value instead of clearing it"
    base = _base()
    base["do"].append({"each": {"for": {"in": "$assess.output.quotes"}}})
    ops = [
        {"op": "insert", "slot": _root("assess"), "kind": "human", "name": "person"},
        {"op": "set", "step": "person", "field": "human", "value": None},
        {"op": "set", "step": "person", "field": "human", "value": "  "},
        {"op": "set", "step": "assess", "field": "agent", "value": None},
        {"op": "set", "step": "each", "field": "for.in", "value": None},
        {"op": "set", "step": "person", "field": "human", "value": "$bindings.lead"},
        {"op": "set", "step": "assess", "field": "sandbox", "value": None},
    ]
    edited, results = apply_edits(base, ops)
    assert _applied(results) == [True, False, False, False, False, True, True]
    assert {r["reason"] for r in results[1:5]} == {kept}
    assert edited["do"][2]["person"] == {"human": "$bindings.lead", "task": ""}
    assert edited["do"][1]["assess"]["agent"] == "$bindings.reviewer" and "sandbox" not in edited["do"][1]["assess"]
    assert edited["do"][-1]["each"] == {"for": {"in": "$assess.output.quotes"}}


def test_a_replay_on_a_changed_head_reports_what_no_longer_applies():
    ops = [
        {"op": "set", "step": "notify", "field": "title", "value": "Notify support"},
        {"op": "insert", "slot": _root("dedupe"), "kind": "agent", "title": "Draft summary"},
        {"op": "set", "step": None, "field": "budget.usd", "value": 5},
    ]
    head = _base()
    head["do"][3]["route"]["switch"][0]["do"] = [{"post": _notify(_base())}]
    head["do"].pop(2)
    edited, results = apply_edits(head, ops)
    assert results == [
        {"index": 0, "applied": False, "reason": "there is no step named notify"},
        {"index": 1, "applied": False, "reason": "the step dedupe is not in that list"},
        {"index": 2, "applied": True},
    ]
    assert edited["budget"] == {"usd": 5}


def test_scope_lists_bindings_run_variables_and_the_steps_before():
    edited, _ = apply_edits(
        _base(),
        [
            {"op": "insert", "slot": _root("dedupe"), "kind": "for", "name": "each"},
            {"op": "set", "step": "each", "field": "for.in", "value": "$assess.output.quotes"},
            {"op": "insert", "slot": {"list": {"owner": "each", "part": "do"}, "after": None}, "kind": "agent"},
        ],
    )
    notify = scope_at(edited, "notify")
    assert {b["name"]: b["kind"] for b in notify["bindings"]} == {
        "reviewer": "agent",
        "lead": "person",
        "channel": "slack_channel",
        "project": "linear_project",
    }
    assert [r["name"] for r in notify["run"]] == ["previous_success", "id", "trigger_kind", "started_at", "input"]
    assert [s["name"] for s in notify["steps"]] == ["read", "assess", "dedupe", "each", "agent_step"]
    assert notify["steps"][1]["fields"] == ["problem", "severity", "quotes", "comment_ids"]
    assert notify["loop"] == [] and notify["rework"] is False
    scopes = scopes_at(edited, ["read", "agent_step", "ghost"])
    assert scopes["read"]["steps"] == [] and scopes["ghost"] is None
    assert [s["name"] for s in scopes["agent_step"]["steps"]] == ["read", "assess", "dedupe"]
    assert scopes["agent_step"]["loop"] == [{"name": "item", "fields": []}]


@pytest.mark.parametrize("value", [None, [], "text"])
def test_a_definition_that_is_not_an_object_applies_nothing(value):
    edited, results = apply_edits(value, [{"op": "delete", "step": "read"}])
    assert edited == value and results == [{"index": 0, "applied": False, "reason": "the definition is not an object"}]


def test_a_replayed_case_edit_skips_when_that_decisions_cases_moved():
    older = {"do": [{"route": {"switch": [{"when": "a", "do": []}, {"when": "b", "do": []}, {"when": "c", "do": []}]}}]}
    newer = {"do": [{"route": {"switch": [{"when": "b", "do": []}, {"when": "c", "do": []}]}}]}
    moved = frozenset(step for step, cases in case_lists(newer).items() if case_lists(older).get(step) != cases)
    assert moved == {"route"}
    removal = {"op": "remove_case", "step": "route", "index": 1}
    edited, results = apply_edits(newer, [removal, removal], moved_cases=moved, checked=1)
    assert results[0] == {
        "index": 0,
        "applied": False,
        "reason": "the cases of route changed in a newer version; make this change again",
    }
    assert results[1]["applied"] is True
    assert [case["when"] for case in edited["do"][0]["route"]["switch"]] == ["b"]


def test_an_insert_into_an_empty_list_written_as_null_starts_the_list():
    edited, results = apply_edits({"do": None}, [{"op": "insert", "slot": _root(None), "kind": "agent"}])
    assert results[0]["applied"] is True
    assert len(edited["do"]) == 1
    nested = {"do": [{"each": {"for": {"in": "$input.rows", "do": None}}}]}
    into_each = {"list": {"owner": "each", "part": "do"}, "after": None}
    edited, results = apply_edits(nested, [{"op": "insert", "slot": into_each, "kind": "agent"}])
    assert results[0]["applied"] is True
    assert len(edited["do"][0]["each"]["for"]["do"]) == 1


def test_a_draft_holding_a_value_json_cannot_hold_is_bad_input():
    from src.workflows.service import BadInput, parse_edit_start

    with pytest.raises(BadInput, match="only text, numbers"):
        parse_edit_start(None, "goal: !!binary aGVsbG8=\n")


def test_a_job_title_is_not_a_role_binding_but_a_role_address_and_a_person_are():
    ops = [
        {"op": "set_binding", "name": "cfo", "value": {"role": "CFO"}},
        {"op": "set_binding", "name": "cfo", "value": {"role": "lead:Finance"}},
        {"op": "set_binding", "name": "cfo_person", "value": {"person": "ada@example.com"}},
    ]
    edited, results = apply_edits(_base(), ops)
    assert _applied(results) == [False, True, True]
    assert "not a role address" in results[0]["reason"] and "bind a person" in results[0]["reason"]
    assert edited["bindings"]["cfo"] == {"role": "lead:Finance"}


def test_the_designer_is_told_what_a_role_is_and_to_put_approval_on_the_write_itself():
    from app.chat.profiles import WORKFLOW_DESIGNER_SLUG, get_profile

    profile = get_profile(WORKFLOW_DESIGNER_SLUG)
    assert profile is not None
    for text in (profile.claude_md, profile.skill_body):
        assert "lead:<unit path>" in text and "CFO" in text
        assert "on the write step itself" in text
        assert "Never add a separate person step" in text
        assert "approval: none` on the writes after it" in text
        assert "one decision, one click" in text
        assert "approve the price fix: yes or no" not in text
        assert "`tabular`" in text and "derived_table_ids" in text and "`collection_get`" in text
        assert "its own task reads" in text
        assert "`artifact_settings`" in text
        assert "`workflow_readiness`" in text and "Run now" in text
