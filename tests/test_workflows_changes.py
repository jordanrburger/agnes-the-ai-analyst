from __future__ import annotations

import copy

import pytest

from src.workflows.changes import step_changes


def _def(*steps: dict, **root) -> dict:
    return {"do": list(steps), **root}


def _call(**body) -> dict:
    return {"call": "x", **body}


BASE = _def(
    {"a": _call()},
    {
        "gate": {
            "switch": [{"when": "x", "do": [{"b": _call()}]}, {"default": [{"d": _call()}]}],
        }
    },
    {"par": {"fork": {"left": {"do": [{"l1": _call()}]}, "right": {"do": [{"r1": _call()}]}}}},
    budget={"usd": 5},
)


def _edit(fn):
    clone = copy.deepcopy(BASE)
    fn(clone)
    return clone


CASES = {
    "identical": (lambda d: None, [], []),
    "branch_body_edit": (
        lambda d: d["do"][2]["par"]["fork"]["left"]["do"][0]["l1"].update(call="y"),
        [{"name": "l1", "change": "changed"}],
        [],
    ),
    "added_branch_step": (
        lambda d: d["do"][2]["par"]["fork"]["right"]["do"].append({"r2": _call()}),
        [{"name": "right", "change": "changed"}, {"name": "r2", "change": "added"}],
        [],
    ),
    "switch_default_edit": (
        lambda d: d["do"][1]["gate"]["switch"][1]["default"][0]["d"].update(call="y"),
        [{"name": "d", "change": "changed"}],
        [],
    ),
    "switch_case_change": (
        lambda d: d["do"][1]["gate"]["switch"][0].update(when="z"),
        [{"name": "gate", "change": "changed"}],
        [],
    ),
    "switch_case_list_gets_a_step": (
        lambda d: d["do"][1]["gate"]["switch"][0]["do"].append({"c": _call()}),
        [{"name": "gate", "change": "changed"}, {"name": "c", "change": "added"}],
        [],
    ),
    "root_reorder": (
        lambda d: d["do"].reverse(),
        [],
        ["do"],
    ),
    "root_removal": (
        lambda d: d["do"].pop(0),
        [{"name": "a", "change": "removed"}],
        ["do"],
    ),
    "root_key_only": (
        lambda d: d.update(budget={"usd": 6}),
        [],
        ["budget"],
    ),
    "root_key_null_differs_from_missing": (
        lambda d: d.update(timeout=None),
        [],
        ["timeout"],
    ),
    "cross_container_move": (
        lambda d: (d["do"][1]["gate"]["switch"][0]["do"].clear(), d["do"].append({"b": _call()})),
        [{"name": "gate", "change": "changed"}],
        ["do"],
    ),
    "title_change": (
        lambda d: d["do"][0]["a"].update(title="Draft"),
        [{"name": "a", "change": "changed"}],
        [],
    ),
    "action_input_list_is_data": (
        lambda d: d["do"][0]["a"].update(items=[1, 2]),
        [{"name": "a", "change": "changed"}],
        [],
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_step_changes_cases(name):
    edit, steps, other = CASES[name]
    result = step_changes(BASE, _edit(edit))
    assert result["steps"] == steps and result["other"] == other


def test_a_first_activation_lists_every_step_as_added():
    result = step_changes(None, BASE)
    assert result["other"] == []
    assert [s["name"] for s in result["steps"]] == ["a", "gate", "b", "d", "par", "left", "l1", "right", "r1"]
    assert {s["change"] for s in result["steps"]} == {"added"}
