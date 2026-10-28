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


def test_a_word_longer_than_a_text_answer_may_be_is_refused_in_the_definition():
    definition = copy.deepcopy(BASE)
    definition["trigger"]["form"]["fields"] = {"choice": ["short", "x" * 4001]}
    assert "invalid_trigger" in _codes(definition)


def test_an_undeclared_key_is_refused_even_when_its_value_is_empty():
    schema = form_rules.schema_for(BASE)
    cleaned, problems = form_rules.clean_input(schema, {"title": "Laptop", "admin_override": ""})
    assert cleaned is None and problems


def test_a_number_digest_is_the_same_before_and_after_the_database_stores_it():
    assert form_rules.input_digest({"n": 1e22}) == form_rules.input_digest({"n": 10**22})
    assert form_rules.input_digest({"n": 1.5e300}) == form_rules.input_digest({"n": 15 * 10**299})
    assert form_rules.input_digest({"n": 0.1}) != form_rules.input_digest({"n": 0})


def test_every_person_named_as_an_approver_is_found_including_the_rework_alternative():
    definition = {
        "do": [
            {"a": {"approval": "person($bindings.one)"}},
            {"b": {"approval": ["agent($bindings.bot) or person($bindings.two)"]}},
            {"c": {"approval": "none"}},
        ]
    }
    assert form_rules.approver_bindings(definition) == {"one", "two"}


def test_only_approvals_of_real_steps_name_an_approver():
    definition = {
        "trigger": {"form": {"fields": {"who": ["person($bindings.alice)", "x"]}}},
        "do": [
            {"approval": {"call": "slack.post_message", "input": {"text": "x"}, "approval": "person($bindings.bob)"}},
            {"ctl": {"switch": [{"when": "true", "do": [{"s": {"approval": "person($bindings.carol)"}}]}]}},
            {"loop": {"for": {"max_iterations": 2, "do": [{"t": {"approval": "person($bindings.dave)"}}]}}},
        ],
    }
    assert form_rules.approver_bindings(definition) == {"bob", "carol", "dave"}


def test_a_choice_that_could_never_be_submitted_is_refused_in_the_definition():
    for word in ("bad\x00word", "line\nbreak", "lone\ud800"):
        definition = copy.deepcopy(BASE)
        definition["trigger"]["form"]["fields"] = {"choice": ["fine", word]}
        assert "invalid_trigger" in _codes(definition), word


def test_a_service_account_or_system_identity_cannot_use_a_form():
    from fastapi import HTTPException

    from app.api.workflow_forms import _person

    assert _person({"id": "u1", "kind": "human"}) == "u1"
    for kind in ("service", "system"):
        with pytest.raises(HTTPException) as refused:
            _person({"id": "u2", "kind": kind})
        assert refused.value.status_code == 403


def test_a_blank_or_padded_choice_is_refused_in_the_definition():
    for word in (" ", "padded ", " padded"):
        definition = copy.deepcopy(BASE)
        definition["trigger"]["form"]["fields"] = {"choice": ["normal", word]}
        assert "invalid_trigger" in _codes(definition), repr(word)


def test_a_chat_or_connector_session_cannot_use_a_form_but_a_person_session_and_token_can():
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.auth.dependencies import require_person_credential

    person = {"id": "u1", "kind": "human"}

    def ask(payload):
        return require_person_credential(SimpleNamespace(state=SimpleNamespace(token_payload=payload)), person)

    assert ask({"typ": "session"}) is person
    assert ask({"typ": "pat"}) is person
    for payload in ({"typ": "session", "scope": "chat"}, {"typ": "session", "scope": "mcp-oauth"}):
        with pytest.raises(HTTPException) as refused:
            ask(payload)
        assert refused.value.status_code == 403
