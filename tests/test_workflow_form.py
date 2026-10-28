from __future__ import annotations

import copy

import pytest

from src.workflows import form as form_rules
from src.workflows.validator import validate_definition

BASE = {
    "dsl": 1,
    "workflow": "intake",
    "goal": "Collect a request",
    "bindings": {
        "boss": {"person": "boss@example.com"},
        "alice": {"person": "alice@example.com"},
        "chan": {"slack_channel": "#ops"},
    },
    "trigger": {
        "form": {
            "fields": {"title": "string", "level?": ["low", "high"], "count?": "integer"},
            "by": ["$bindings.alice"],
        }
    },
    "do": [{"ask": {"human": "$bindings.boss", "task": "Look at the request", "output_schema": {"ok": "bool"}}}],
}


def _codes(definition: dict) -> list[str]:
    return [issue.code for issue in validate_definition(definition).errors]


def _write_step(channel: str, approval: str) -> list[dict]:
    return [{"send": {"call": "slack.post_message", "input": {"channel": channel, "text": "x"}, "approval": approval}}]


def test_a_form_takes_flat_shorthand_fields_and_never_json_schema():
    assert _codes(BASE) == []
    normalized = validate_definition(BASE).normalized
    assert normalized["trigger"] == BASE["trigger"]

    for fields in (
        {"type": "object", "properties": {"a": {"type": "string"}}},
        {"a": {"b": "string"}},
        {"a": ["string"]},
        {"a": "any"},
        {},
    ):
        definition = copy.deepcopy(BASE)
        definition["trigger"]["form"]["fields"] = fields
        assert _codes(definition), fields


def test_a_person_who_may_submit_cannot_also_approve_what_the_form_starts():
    definition = copy.deepcopy(BASE)
    definition["do"] = _write_step("$bindings.chan", "person($bindings.alice)")
    assert "form_submitter_approves" in _codes(definition)

    escalated = copy.deepcopy(BASE)
    escalated["do"] = _write_step("$bindings.chan", "person($bindings.boss)")
    assert _codes(escalated) == []


def test_a_destination_never_comes_from_the_submitted_input():
    definition = copy.deepcopy(BASE)
    definition["do"] = _write_step("$run.input.title", "person($bindings.boss)")
    assert "destination_from_data" in _codes(definition)


@pytest.mark.parametrize(
    "answers",
    [
        {},
        {"title": ""},
        {"title": "x", "extra": 1},
        {"title": "x", "level": "urgent"},
        {"title": "x", "count": True},
        {"title": "x", "count": 1.5},
        {"title": "x" * 4001},
        {"title": "bad\x00text"},
        {"title": "x", "count": float("nan")},
        ["title"],
    ],
)
def test_an_answer_that_does_not_fit_the_form_is_refused(answers):
    schema = form_rules.schema_for(BASE)
    cleaned, problems = form_rules.clean_input(schema, answers)
    assert cleaned is None and problems


def test_an_empty_optional_answer_is_dropped_and_a_good_answer_is_kept():
    schema = form_rules.schema_for(BASE)
    cleaned, problems = form_rules.clean_input(schema, {"title": "Laptop", "level": "", "count": 2})
    assert problems == [] and cleaned == {"title": "Laptop", "count": 2}
