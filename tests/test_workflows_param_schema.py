from __future__ import annotations

import dataclasses
from unittest import mock

from src.workflows import contracts, validator
from src.workflows.param_schema import check_values, compile_params, env_for, literal_problems

SPEC = {
    "dry_run?": {"type": "bool", "help": "Report the changes, write nothing."},
    "mode": ["full", "delta"],
    "since?": "date",
    "tables?": ["string"],
    "limits?": {"rows": "int"},
}


def test_the_shorthand_compiles_to_the_param_schema_and_refuses_what_it_cannot_type():
    schema, problems = compile_params(SPEC)
    assert problems == []
    assert schema["required"] == ["mode"]
    assert schema["properties"]["dry_run"] == {"type": "boolean", "description": "Report the changes, write nothing."}
    assert schema["properties"]["since"] == {"type": "string", "format": "date"}
    assert schema["properties"]["tables"]["items"]["maxLength"] == 4000
    for bad in ({"x": "any"}, {"X": "int"}, {"a": {"type": "int", "help": ""}}, {}, {"a": [[[["int"]]]]}):
        assert compile_params(bad)[0] is None


def test_values_are_checked_by_name_requirement_type_and_date():
    schema, _ = compile_params(SPEC)
    assert check_values(schema, {"mode": "full", "since": "2026-11-21", "limits": {"rows": 5}})[1] == []
    for raw, word in (
        ({"mode": "full", "extra": 1}, "declares no such param"),
        ({"dry_run": True}, "needs this param"),
        ({"mode": "full", "dry_run": "yes"}, "boolean"),
        ({"mode": "full", "since": "2026-13-01"}, "not a date"),
    ):
        values, problems = check_values(schema, raw)
        assert values is None and word in problems[0]
    assert literal_problems(schema, {"mode": "$trigger.mode", "dry_run": "$steps.a.output.x"}) == []
    assert check_values(None, {"mode": "full"})[0] is None
    assert check_values(schema, {"mode": "full", "ghost": None})[0] is None
    assert check_values(schema, {"mode": "full", "dry_run": None}) == ({"mode": "full"}, [])
    assert [kind for _, _, kind in literal_problems(schema, {"mode": None})] == ["missing"]


def _save(params: dict | None, *, instance: bool) -> validator.ValidationResult:
    schema, _ = compile_params(SPEC)
    call = {"app": "sync-app", "job": "sync", **({"params": params} if params is not None else {})}
    definition = {
        "workflow": "t",
        "goal": "Sync.",
        "trigger": {"manual": {}},
        "budget": {"usd": 1, "minutes": 9},
        "do": [{"sync": {"call": "app.run_job", "approval": "none", "input": call}}],
    }
    ctx = validator.ValidationContext(instance_only=instance, resolve_job_params=lambda app, job: (True, schema))
    with mock.patch("src.workflows.contracts._available", return_value=True):
        return validator.validate_definition(definition, ctx)


def test_a_save_refuses_wrong_params_warns_on_a_missing_one_and_tells_a_personal_workflow_nothing():
    assert [e.code for e in _save({"mode": "weekly"}, instance=True).errors] == ["job_params_invalid"]
    missing = _save(None, instance=True)
    assert missing.errors == [] and [w.code for w in missing.warnings] == ["job_param_missing"]
    personal = _save({"mode": "weekly"}, instance=False)
    assert "job_params_invalid" not in [e.code for e in personal.errors]
    assert "weekly" not in " ".join(e.message for e in personal.errors)


def test_values_reach_the_job_as_variables():
    assert env_for({"dry_run": True, "mode": "full", "limits": {"rows": 5}, "tables": ["a", "b"]}) == {
        "AGNES_JOB_PARAM_DRY_RUN": "true",
        "AGNES_JOB_PARAM_LIMITS": '{"rows":5}',
        "AGNES_JOB_PARAM_MODE": "full",
        "AGNES_JOB_PARAM_TABLES": '["a","b"]',
    }


def test_an_activation_pinned_before_params_still_matches_the_run_job_contract():
    contract = contracts.REGISTRY[contracts.APP_JOB_CONTRACT]
    before = dataclasses.replace(
        contract, inputs=tuple(i for i in contract.inputs if i.name != "params"), earlier_fingerprints=()
    )
    assert before.fingerprint() == contracts.APP_JOB_FINGERPRINT_BEFORE_PARAMS != contract.fingerprint()
    assert contract.pin_matches(before.fingerprint()) and contract.pin_matches(contract.fingerprint())
    assert not contract.pin_matches("sha256:other")
