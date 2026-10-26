from __future__ import annotations

import copy
from pathlib import Path

import pytest

from app.agent_execution_policy import ExecutionPolicy
from src.workflows import contracts
from src.workflows.canonical import DefinitionParseError, parse_definition_text
from src.workflows.profiles import compose_step_profile
from src.workflows.validator import ResolvedWorkflow, ValidationContext, validate_definition

FIXTURE = Path(__file__).parent / "fixtures" / "workflows" / "linear_watch.yaml"


def _base() -> dict:
    return parse_definition_text(FIXTURE.read_text(encoding="utf-8"))


def _notify(d: dict) -> dict:
    return d["do"][3]["route"]["switch"][0]["do"][0]["notify"]


def _codes(raw: dict, ctx: ValidationContext | None = None) -> list[str]:
    return [i.code for i in validate_definition(raw, ctx).errors]


def test_the_linear_watch_validates_and_its_digest_ignores_key_order():
    first = validate_definition(_base())
    assert first.valid, [i.public() for i in first.errors]
    assert set(first.contracts) == {"linear.read_comments", "slack.post_message"}
    assert first.disclosure["acknowledgements_required"][0]["destination"]["kind"] == "slack_channel"

    reordered = dict(reversed(list(_base().items())))
    assert validate_definition(reordered).digest == first.digest

    changed = _base()
    changed["goal"] = "Another goal"
    assert validate_definition(changed).digest != first.digest


def _drop_approval(d: dict) -> None:
    _notify(d).pop("approval")


def _destination_from_output(d: dict) -> None:
    _notify(d)["input"]["channel"] = "$assess.output.channel"


def _destination_wrong_kind(d: dict) -> None:
    _notify(d)["input"]["channel"] = "$bindings.project"


def _unbounded_loop(d: dict) -> None:
    d["do"].append({"again": {"for": {"in": "$assess.output.quotes", "do": [{"inner": {"by": "$assess.output.x"}}]}}})


def _nested_loop_limit(d: dict) -> None:
    d["do"].append(
        {
            "again": {
                "for": {
                    "max_iterations": 99,
                    "in": "$assess.output.quotes",
                    "do": [{"inner": {"by": "$assess.output.x"}}],
                }
            }
        }
    )


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda d: _notify(d).update(action="email.send"), "unknown_action"),
        (_destination_from_output, "destination_from_data"),
        (_destination_wrong_kind, "destination_not_bound"),
        (_drop_approval, "approval_required"),
        (lambda d: d["do"][0]["read"].update(tools=["slack.post_message"]), "tool_not_read_only"),
        (lambda d: d["do"][0]["read"].update(tools=["x.y"]), "unknown_tool"),
        (lambda d: d["do"].append({"read": {"by": "$assess.output.x"}}), "duplicate_step_name"),
        (lambda d: d["do"][1]["assess"].update(task="see $nothing.x"), "unknown_reference"),
        (lambda d: d["do"][0]["read"]["input"].update(x="$assess.output"), "unknown_reference"),
        (lambda d: d["do"][3]["route"]["switch"][0].update(when="drop table"), "invalid_expression"),
        (_unbounded_loop, "loop_unbounded"),
        (_nested_loop_limit, "loop_unbounded"),
        (lambda d: d["do"][0]["read"].update(output_schema={"a": "strng"}), "invalid_output_schema"),
        (lambda d: d.update(trigger={"schedule": "every 1m"}), "invalid_schedule"),
        (lambda d: d["do"][0]["read"].update(bogus=1), "schema"),
        (lambda d: d["do"][0]["read"].update(call="slack.post_message"), "ambiguous_step"),
        (lambda d: d["do"][1]["assess"].update(profile={"sandbox_template": "big"}), "sandbox_template_not_allowed"),
        (lambda d: d.pop("goal"), "schema"),
        (lambda d: _notify(d).update(retry={"max_attempts": 2}), "retry_not_allowed"),
        (lambda d: d["do"][0]["read"].update(retry={"max_attempts": 9}), "schema"),
    ],
)
def test_each_rejection_class_is_reported_with_its_code(mutate, code):
    raw = _base()
    mutate(raw)
    assert code in _codes(raw)


def test_a_step_profile_may_only_narrow_its_agent():
    policy = ExecutionPolicy(allowed_templates=("small", "big"), allowed_egress_hosts=("*.example.com",))
    raw = _base()
    raw["do"][1]["assess"]["profile"] = {"sandbox_template": "small", "max_turns": 50}

    def resolver(slug):
        return {"max_turns": 20, "egress_allow": []}

    narrowing = ValidationContext(policy=policy, resolve_agent_profile=resolver)
    assert "profile_widens_agent" in _codes(raw, narrowing)

    raw["do"][1]["assess"]["profile"] = {"sandbox_template": "small", "max_turns": 10}
    assert validate_definition(raw, narrowing).valid

    assert compose_step_profile({"max_turns": 20, "run_budget_usd": 5.0}, {"max_turns": 50, "run_budget_usd": 1.0}) == {
        "sandbox_template": None,
        "egress_allow": [],
        "max_turns": 20,
        "tool_timeout_s": None,
        "run_budget_usd": 1.0,
    }
    assert compose_step_profile({"egress_allow": ["a.example.com"]}, {"egress_allow": ["b.example.com"]}) is None
    assert compose_step_profile({"max_turns": 7}, None) == {"max_turns": 7}


def _nested(d: dict) -> None:
    d["do"].append({"child": {"workflow": "art_child", "digest": "sha256:" + "a" * 64}})


def _resolver(table: dict):
    return lambda ref, digest: table.get(ref)


def _child(owner: str, *refs: str) -> ResolvedWorkflow:
    steps = [{f"g{i}": {"workflow": ref, "digest": "sha256:" + "b" * 64}} for i, ref in enumerate(refs)]
    return ResolvedWorkflow("x", owner, {"do": steps}, "sha256:" + "c" * 64)


def test_nesting_is_bounded_acyclic_and_same_owner():
    ctx = lambda table: ValidationContext(resolve_workflow=_resolver(table), owner_user_id="u1", artifact_id="root")
    cycle = {"art_child": _child("u1", "art_self"), "art_self": _child("u1", "art_child")}
    raw = _base()
    _nested(raw)
    assert "nested_cycle" in _codes(raw, ctx(cycle))

    deep = {
        "art_child": _child("u1", "art_2"),
        "art_2": _child("u1", "art_3"),
        "art_3": _child("u1", "art_4"),
        "art_4": _child("u1"),
    }
    assert "nested_too_deep" in _codes(raw, ctx(deep))
    assert "nested_other_owner" in _codes(raw, ctx({"art_child": _child("u2")}))
    assert "nested_not_found" in _codes(raw, ctx({}))
    assert validate_definition(raw, ctx({"art_child": _child("u1")})).valid
    unchecked = validate_definition(raw)
    assert unchecked.valid and [w.code for w in unchecked.warnings if w.code == "nesting_unchecked"]


def test_yaml_aliases_duplicate_keys_and_oversize_are_refused():
    with pytest.raises(DefinitionParseError):
        parse_definition_text("a: &x [1]\nb: *x\n")
    with pytest.raises(DefinitionParseError):
        parse_definition_text("a: 1\na: 2\n")
    with pytest.raises(DefinitionParseError):
        parse_definition_text("a: " + "x" * (300 * 1024))


def test_contract_drift_is_detected_for_a_changed_or_removed_contract():
    pinned = contracts.fingerprints_for({"slack.post_message", "linear.read_comments"})
    assert contracts.detect_drift(pinned) == []
    stale = {**pinned, "slack.post_message": "sha256:" + "0" * 64, "gone.action": "sha256:" + "1" * 64}
    drift = {d.name: d.code for d in contracts.detect_drift(stale)}
    assert drift == {"slack.post_message": "changed", "gone.action": "removed"}


def test_the_definition_is_not_mutated_by_validation():
    raw = _base()
    before = copy.deepcopy(raw)
    validate_definition(raw)
    assert raw == before


def test_a_pathologically_deep_definition_is_refused_instead_of_crashing_the_validator():
    body: dict = {"agent": "a"}
    for index in range(400):
        body = {"switch": [{"when": "true", "do": [{f"s{index}": body}]}]}
    deep = {"workflow": "w", "goal": "g", "do": [{"top": body}]}
    assert _codes(deep) == ["too_deep"]
    with pytest.raises(DefinitionParseError):
        parse_definition_text("a: " + "[" * 100000 + "]" * 100000)


def test_an_agent_or_read_step_may_retry_with_a_bounded_policy():
    raw = _base()
    raw["do"][0]["read"]["retry"] = {"max_attempts": 3}
    result = validate_definition(raw)
    assert result.valid
    assert result.normalized["do"][0]["read"]["retry"] == {"max_attempts": 3, "backoff_seconds": 0}
