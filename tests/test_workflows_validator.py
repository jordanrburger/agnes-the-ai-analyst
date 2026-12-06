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
    assert set(first.contracts) == {"agent.start", "linear.read_comments", "slack.post_message"}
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
        (lambda d: _notify(d).update(action="email.fax"), "unknown_action"),
        (_destination_from_output, "destination_from_data"),
        (_destination_wrong_kind, "destination_not_bound"),
        (_drop_approval, "approval_required"),
        (lambda d: d["do"][0]["read"].update(tools=["slack.post_message"]), "tool_not_read_only"),
        (lambda d: d["do"][0]["read"].update(tools=["x.y"]), "unknown_tool"),
        (lambda d: d["do"].append({"read": {"by": "$assess.output.x"}}), "duplicate_step_name"),
        (lambda d: d["do"][1]["assess"].update(task="see $nothing.x"), "unknown_reference"),
        (lambda d: d["do"][0]["read"]["input"].update(x="$assess.output"), "unknown_reference"),
        (lambda d: d["do"][3]["route"]["switch"][0].update(when="drop table"), "invalid_expression"),
        (
            lambda d: d["do"][1]["assess"].update(checks=[{"validate": "(" * 240 + "true" + ")" * 240}]),
            "invalid_expression",
        ),
        (_unbounded_loop, "loop_unbounded"),
        (_nested_loop_limit, "loop_unbounded"),
        (lambda d: d["do"][0]["read"].update(output_schema={"a": "strng"}), "invalid_output_schema"),
        (lambda d: d.update(trigger={"schedule": "every 1m"}), "invalid_schedule"),
        (lambda d: d["do"][0]["read"].update(bogus=1), "schema"),
        (lambda d: d["do"][0]["read"].update(call="slack.post_message"), "ambiguous_step"),
        (lambda d: d["do"][1]["assess"].update(profile={"sandbox_template": "big"}), "sandbox_template_not_allowed"),
        (lambda d: _notify(d).update(approval="agent"), "invalid_approval"),
        (lambda d: _notify(d)["input"].update(text="Problem: $assess.output.quote"), "unknown_output_field"),
        (lambda d: d.pop("goal"), "schema"),
        (lambda d: _notify(d).update(retry={"max_attempts": 2}), "retry_not_allowed"),
        (lambda d: d["do"][0]["read"].update(retry={"max_attempts": 9}), "schema"),
    ],
)
def test_each_rejection_class_is_reported_with_its_code(mutate, code):
    raw = _base()
    mutate(raw)
    assert code in _codes(raw)


def test_a_check_may_test_its_own_steps_output():
    raw = _base()
    raw["do"][1]["assess"]["checks"].append({"validate": "$assess.output.problem == true"})
    raw["do"][1]["assess"]["checks"].append({"validate": "$assess.output.severity == '$assess.output.nope'"})
    assert _codes(raw) == []
    raw["do"][1]["assess"]["checks"].append({"validate": "$assess.output.problme == true"})
    assert _codes(raw) == ["unknown_output_field"]
    long_check = " or ".join(["$assess.output.problem == true"] * 10) + " or $assess.output.problme == true"
    raw["do"][1]["assess"]["checks"][-1] = {"validate": long_check}
    assert len(long_check) > 300 and _codes(raw) == ["unknown_output_field"]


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
    assert (
        compose_step_profile({"egress_allow": ["a.example.com"]}, {"egress_allow": ["b.example.com"]})["egress_allow"]
        == []
    )
    assert compose_step_profile({"egress_allow": ["a.example.com"]}, {"egress_allow": []})["egress_allow"] == []
    assert compose_step_profile({"egress_allow": ["a.example.com"]}, {"max_turns": 5})["egress_allow"] == [
        "a.example.com"
    ]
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
    nested = "workflow: w\ngoal: g\ndo: " + "[" * 3000 + "]" * 3000
    try:
        parsed = parse_definition_text(nested)
    except DefinitionParseError:
        return
    assert _codes(parsed) == ["too_deep"]


def test_an_agent_or_read_step_may_retry_with_a_bounded_policy():
    raw = _base()
    raw["do"][0]["read"]["retry"] = {"max_attempts": 3}
    result = validate_definition(raw)
    assert result.valid
    assert result.normalized["do"][0]["read"]["retry"] == {"max_attempts": 3, "backoff_seconds": 0}


def _comment_workflow(body: str, issue: str = "$bindings.result_issue") -> dict:
    return {
        "workflow": "count-report",
        "goal": "Report the row count on the issue",
        "trigger": {"manual": True},
        "bindings": {"result_issue": {"linear_issue": "TEAG-1"}},
        "do": [
            {"count": {"call": "agnes.query", "input": {"sql": "SELECT count(*) FROM orders"}}},
            {"post": {"call": "linear.create_comment", "input": {"body": body, "issue": issue}, "approval": "none"}},
        ],
    }


def test_a_whole_value_reference_to_an_object_is_refused_for_a_text_field():
    result = validate_definition(_comment_workflow("$count.output"))
    refused = [i for i in result.errors if i.code == "input_reference_type"]
    assert len(refused) == 1
    assert refused[0].path.endswith("input.body")
    assert "$count.output.rows.0.0" in refused[0].message


@pytest.mark.parametrize(
    "body",
    [
        "Count: $count.output.rows.0.0",
        "$count.output.sources.0",
        "$count.output.rows.0.0",
        "$count.output.nothing_declared",
    ],
)
def test_a_text_reference_or_an_untyped_path_is_accepted(body):
    assert "input_reference_type" not in _codes(_comment_workflow(body))


def test_a_whole_value_reference_to_a_number_or_list_is_refused_for_text():
    assert "input_reference_type" in _codes(_comment_workflow("$count.output.row_count"))
    assert "input_reference_type" in _codes(_comment_workflow("$count.output.columns"))


def _refused(raw: dict, ctx: ValidationContext | None = None) -> bool:
    return "input_reference_type" in _codes(raw, ctx)


def test_an_optional_input_is_refused_only_when_the_reference_cannot_be_absent():
    raw = _comment_workflow("ok")
    raw["bindings"]["docs"] = {"collection": "col_abc"}
    search = {"call": "agnes.search_collection", "input": {"collection": "$bindings.docs", "query": "terms"}}
    raw["do"].insert(1, {"kb": search})
    search["input"]["top_k"] = "$count.output"
    assert _refused(raw)
    search["input"]["top_k"] = "$count.output.rows.0"
    assert not _refused(raw)
    search["input"]["top_k"] = 3
    raw["do"][2]["post"]["input"]["body"] = "$count.output.rows.0"
    assert _refused(raw)


def test_a_loop_variable_carries_the_item_type_of_the_list():
    raw = _comment_workflow("ok")
    raw["bindings"]["reviewer"] = {"agent": "analyst"}
    raw["do"] = [
        {
            "scan": {
                "agent": "$bindings.reviewer",
                "task": "list",
                "output_schema": {"comments": [{"id": "string", "text": "string"}]},
            }
        },
        {
            "each": {
                "for": {
                    "in": "$scan.output.comments",
                    "as": "comment",
                    "max_iterations": 5,
                    "do": [
                        {
                            "post": {
                                "call": "linear.create_comment",
                                "input": {"body": "$comment", "issue": "$bindings.result_issue"},
                                "approval": "none",
                            }
                        }
                    ],
                }
            }
        },
    ]
    assert _refused(raw)
    raw["do"][1]["each"]["for"]["do"][0]["post"]["input"]["body"] = "$comment.text"
    assert not _refused(raw)


def test_a_union_type_is_refused_only_when_every_alternative_is_incompatible(monkeypatch):
    import dataclasses

    real = contracts.get_contract

    def patched(name):
        found = real(name)
        if name == "agnes.query" and found is not None:
            return dataclasses.replace(found, output_schema=contracts._PHONE_RESULT)
        return found

    monkeypatch.setattr(contracts, "get_contract", patched)
    assert _refused(_comment_workflow("$count.output.duration_s"))
    assert not _refused(_comment_workflow("$count.output.reason"))
    assert not _refused(_comment_workflow("$count.output.summary"))


def test_a_form_field_type_is_checked_through_run_input():
    raw = _comment_workflow("$run.input.count")
    raw["trigger"] = {"form": {"fields": {"count": "integer", "note": "string"}}}
    assert _refused(raw)
    raw["do"][1]["post"]["input"]["body"] = "$run.input.note"
    assert not _refused(raw)


def test_a_nested_workflow_without_an_output_schema_is_an_object():
    raw = _comment_workflow("$child.output")
    raw["do"].insert(1, {"child": {"workflow": "art_child", "digest": "sha256:" + "a" * 64}})
    ctx = ValidationContext(
        resolve_workflow=_resolver({"art_child": _child("u1")}), owner_user_id="u1", artifact_id="root"
    )
    assert _refused(raw, ctx)


def test_a_producer_that_may_not_run_is_possibly_absent_for_an_optional_input():
    def build(wrap):
        raw = _comment_workflow("ok")
        raw["bindings"]["docs"] = {"collection": "col_abc"}
        query = raw["do"].pop(0)
        search = {
            "kb": {
                "call": "agnes.search_collection",
                "input": {"collection": "$bindings.docs", "query": "terms", "top_k": "$count.output"},
            }
        }
        raw["do"] = [wrap(query), search, *raw["do"]]
        return raw

    assert _refused(build(lambda q: q))
    looped = build(lambda q: {"each": {"for": {"while": "true", "max_iterations": 2, "do": [q]}}})
    assert not _refused(looped)
    branched = build(lambda q: {"route": {"switch": [{"when": "true", "do": [q]}, {"default": "end"}]}})
    assert not _refused(branched)

    def inside(wrap):
        raw = build(lambda q: q)
        query, search = raw["do"][0], raw["do"][1]
        raw["do"] = [wrap([query, search]), raw["do"][2]]
        return raw

    assert _refused(inside(lambda steps: {"each": {"for": {"while": "true", "max_iterations": 2, "do": steps}}}))
    assert _refused(inside(lambda steps: {"route": {"switch": [{"when": "true", "do": steps}, {"default": "end"}]}}))


def test_nested_loops_reusing_a_variable_resolve_the_inner_source_with_the_outer_schema():
    raw = _comment_workflow("ok")
    raw["bindings"]["reviewer"] = {"agent": "analyst"}
    post = {
        "post": {
            "call": "linear.create_comment",
            "input": {"body": "$item", "issue": "$bindings.result_issue"},
            "approval": "none",
        }
    }
    raw["do"] = [
        {
            "scan": {
                "agent": "$bindings.reviewer",
                "task": "list",
                "output_schema": {"groups": [{"comments": [{"id": "string"}]}]},
            }
        },
        {
            "outer": {
                "for": {
                    "in": "$scan.output.groups",
                    "max_iterations": 3,
                    "do": [{"inner": {"for": {"in": "$item.comments", "max_iterations": 3, "do": [post]}}}],
                }
            }
        },
    ]
    assert _refused(raw)
    post["post"]["input"]["body"] = "$item.id"
    assert not _refused(raw)


def test_the_whole_run_input_is_the_form_object():
    raw = _comment_workflow("$run.input")
    raw["trigger"] = {"form": {"fields": {"note": "string"}}}
    assert _refused(raw)


def test_control_step_outputs_are_objects():
    looped = _comment_workflow("$each.output")
    looped["do"].insert(
        1, {"each": {"for": {"while": "true", "max_iterations": 2, "do": [{"again": looped["do"][0]["count"]}]}}}
    )
    looped["do"][1]["each"]["for"]["do"][0] = {"again": looped["do"][0]["count"]}
    assert _refused(looped)
    looped["do"][2]["post"]["input"]["body"] = "$each.output.iterations"
    assert _refused(looped)
    forked = _comment_workflow("$parallel.output")
    forked["do"].insert(
        1,
        {
            "parallel": {
                "fork": {
                    "left": {"call": "agnes.query", "input": {"sql": "SELECT 1"}},
                    "right": {"call": "agnes.query", "input": {"sql": "SELECT 2"}},
                }
            }
        },
    )
    assert _refused(forked)


def test_a_boolean_form_field_is_refused_for_an_integer_input():
    raw = _comment_workflow("ok")
    raw["bindings"]["docs"] = {"collection": "col_abc"}
    raw["trigger"] = {"form": {"fields": {"flag": "bool"}}}
    raw["do"].insert(
        1,
        {
            "kb": {
                "call": "agnes.search_collection",
                "input": {"collection": "$bindings.docs", "query": "terms", "top_k": "$run.input.flag"},
            }
        },
    )
    assert _refused(raw)


def _yaml_codes(text: str) -> list[str]:
    return [i.code for i in validate_definition(parse_definition_text(text)).errors]


@pytest.mark.parametrize(
    ("schedule", "valid"),
    [
        ("cron * * * * *", False),
        ("cron 0,10 * * * *", False),
        ("cron */15 * * * *", True),
        ("cron 0 9 * * 1", True),
        ("cron 0,59 0,23 * * 1", True),
    ],
)
def test_a_cron_schedule_respects_the_fifteen_minute_floor(schedule, valid):
    raw = _base()
    raw["trigger"] = {"schedule": schedule}
    assert validate_definition(raw).valid is valid


@pytest.mark.parametrize(
    ("schedule", "valid"),
    [
        ("every 15m", True),
        ("every 8784h", True),
        ("every 8785h", False),
        ("every 527041m", False),
        ("every 999999999999999999999h", False),
    ],
)
def test_an_interval_schedule_has_a_ceiling_of_one_year(schedule, valid):
    raw = _base()
    raw["trigger"] = {"schedule": schedule}
    assert validate_definition(raw).valid is valid


@pytest.mark.parametrize(
    ("schedule", "budget", "codes"),
    [
        ("after 15m", {"minutes": 10}, []),
        ("after 2h", {"minutes": 10080}, []),
        ("after 0m", {"minutes": 10}, ["invalid_schedule"]),
        ("after 1m", {"minutes": 10}, ["invalid_schedule"]),
        ("after 15m", {"usd": 1}, ["time_limit_required"]),
        ("after 15m", {"minutes": 99999999999}, ["time_limit_required"]),
    ],
)
def test_a_delay_schedule_of_a_persons_workflow_starts_at_15_minutes_and_needs_a_bounded_time_limit(
    schedule, budget, codes
):
    raw = _base()
    raw["trigger"] = {"schedule": schedule}
    raw["budget"] = budget
    assert [i.code for i in validate_definition(raw).errors] == codes


@pytest.mark.parametrize(
    ("instance", "schedule", "minutes", "codes"),
    [
        (True, "after 1m", 9, []),
        (True, "after 1m", 10081, ["time_limit_required"]),
        (False, "after 15m", 9, ["app_job_instance_only"]),
    ],
)
def test_only_an_instance_workflow_starts_an_app_job_or_runs_a_minute_after_the_last_run(
    monkeypatch, instance, schedule, minutes, codes
):
    monkeypatch.setattr(contracts, "_available", lambda name: True)
    raw = {
        "workflow": "data-sync",
        "goal": "Start the data sync",
        "trigger": {"schedule": schedule},
        "budget": {"usd": 1, "minutes": minutes},
        "do": [{"sync": {"call": "app.run_job", "approval": "none", "input": {"app": "data-sync", "job": "sync"}}}],
    }
    assert _codes(raw, ValidationContext(instance_only=instance)) == codes


@pytest.mark.parametrize(
    ("trigger", "codes"),
    [
        ({"schedule": "cron 0 7 * * 1-5", "timezone": "Europe/Prague"}, []),
        ({"schedule": "every 3h", "timezone": "Europe/Prague"}, ["invalid_schedule"]),
        ({"schedule": "cron 0 7 * * 1-5", "timezone": "Mars/Olympus"}, ["invalid_schedule"]),
    ],
)
def test_a_time_zone_goes_only_with_a_cron_schedule_and_must_be_known(trigger, codes):
    raw = _base()
    raw["trigger"] = trigger
    result = validate_definition(raw)
    assert [(i.code, i.path) for i in result.errors] == [(code, "trigger.timezone") for code in codes]
    if not codes:
        assert result.normalized["trigger"] == trigger


def test_a_zoned_schedule_keeps_its_clock_time_across_daylight_saving_changes():
    from datetime import UTC, datetime

    from src.workflows.engine import jobs

    zoned = {"schedule": "cron 30 2 * * *", "timezone": "Europe/Prague"}
    spring = jobs.upcoming_slots(zoned, datetime(2026, 3, 28, 12, 0, tzinfo=UTC))
    assert spring == [
        datetime(2026, 3, 29, 1, 0, tzinfo=UTC),
        datetime(2026, 3, 30, 0, 30, tzinfo=UTC),
        datetime(2026, 3, 31, 0, 30, tzinfo=UTC),
    ]
    autumn = jobs.upcoming_slots(zoned, datetime(2026, 10, 24, 12, 0, tzinfo=UTC))
    assert autumn == [
        datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
        datetime(2026, 10, 26, 1, 30, tzinfo=UTC),
        datetime(2026, 10, 27, 1, 30, tzinfo=UTC),
    ]
    noon = datetime(2026, 3, 30, 12, 0, tzinfo=UTC)
    assert jobs.latest_slot("cron 0 7 * * *", noon, datetime(2026, 3, 31, 6, 0, tzinfo=UTC), "Europe/Prague") == (
        datetime(2026, 3, 31, 5, 0, tzinfo=UTC)
    )
    assert jobs.upcoming_slots({"schedule": "cron 0 7 * * *"}, noon)[0] == datetime(2026, 3, 31, 7, 0, tzinfo=UTC)
    assert jobs.upcoming_slots({"schedule": "every 3h"}, noon) == []


def test_a_check_nests_up_to_32_parentheses_and_a_deeper_one_is_refused_naming_the_limit():
    raw = _base()
    raw["do"][1]["assess"].update(checks=[{"validate": "(" * 32 + "true" + ")" * 32}])
    assert validate_definition(raw).valid
    raw["do"][1]["assess"].update(checks=[{"validate": "(" * 33 + "true" + ")" * 33}])
    assert [(i.code, "32" in i.message) for i in validate_definition(raw).errors] == [("invalid_expression", True)]


def test_one_unusable_schedule_does_not_stop_the_others_from_starting(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src import repositories
    from src.workflows.engine import jobs

    activated = datetime(2026, 1, 1, tzinfo=UTC)

    def candidate(activation_id: str, schedule: str) -> dict:
        return {"activation_id": activation_id, "schedule": schedule, "activated_at": activated, "budget_usd": None}

    started: list[str] = []

    class Engine:
        def schedule_candidates(self):
            return [candidate("bad", "every 999999999999999999999h"), candidate("good", "every 15m")]

    class Runs:
        def create_root_run(self, *, activation_id, **kwargs):
            started.append(activation_id)
            return {"id": f"run-{activation_id}"}, True

    monkeypatch.setattr(repositories, "workflow_engine_repo", lambda: Engine())
    monkeypatch.setattr(repositories, "workflow_runs_repo", lambda: Runs())
    monkeypatch.setattr(jobs, "kick_run", lambda run_id: None)
    assert jobs.start_due_schedules(activated + timedelta(hours=1)) == 1
    assert started == ["good"]


@pytest.mark.parametrize(
    "patch",
    [
        lambda n: n.update(checks=[{"validate": "false"}]),
        lambda n: n.update(approval=[]),
    ],
)
def test_a_call_step_refuses_checks_it_would_not_enforce_and_an_empty_approval(patch):
    raw = _base()
    patch(_notify(raw))
    assert not validate_definition(raw).valid


def test_a_loop_runs_over_a_list_or_while_a_condition_holds_never_both():
    raw = _base()
    raw["do"].append(
        {
            "again": {
                "for": {
                    "in": "$assess.output.quotes",
                    "while": "false",
                    "max_iterations": 2,
                    "do": [{"inner": {"by": "$assess.output.x"}}],
                }
            }
        }
    )
    assert not validate_definition(raw).valid


def test_a_nested_workflow_cannot_sit_inside_a_loop():
    raw = _base()
    raw["do"].append(
        {
            "again": {
                "for": {
                    "max_iterations": 2,
                    "in": "$assess.output.quotes",
                    "do": [{"child": {"workflow": "art_child", "digest": "sha256:" + "a" * 64}}],
                }
            }
        }
    )
    assert "nested_in_loop" in _codes(raw)


def test_agent_bindings_loop_variables_and_untyped_agent_output_are_checked():
    raw = _base()
    raw["bindings"]["reviewer"] = {"agent": "NOT A SLUG"}
    assert "invalid_binding" in _codes(raw)

    raw = _base()
    del raw["do"][1]["assess"]["output_schema"]
    assert "agent_output_untyped" in _codes(raw)

    raw = _base()
    loop = {"max_iterations": 2, "in": "$assess.output.quotes", "as": "read", "do": [{"x": {"by": "$read"}}]}
    raw["do"].append({"again": {"for": loop}})
    assert "loop_variable_shadows" in _codes(raw)


def test_values_that_are_not_json_are_refused_instead_of_crashing():
    raw = _base()
    raw["do"][0]["read"]["input"]["x"] = b"Hello"
    assert _codes(raw) == ["not_json"]
    raw = _base()
    raw["budget"] = {"usd": float("nan")}
    assert _codes(raw) == ["not_json"]
    text = FIXTURE.read_text().replace("since: $run.previous_success", "since: !!binary SGVsbG8=")
    assert _yaml_codes(text) == ["not_json"]


def test_an_action_input_must_have_the_type_its_contract_declares():
    raw = _base()
    _notify(raw)["input"]["text"] = {"channel": "C456"}
    assert "input_field_type" in _codes(raw)
    _notify(raw)["input"]["text"] = "Found: $assess.output"
    assert validate_definition(raw).valid


def test_agent_steps_pin_the_agent_start_contract():
    assert "agent.start" in validate_definition(_base()).contracts


def test_disclosure_names_the_project_that_is_actually_read():
    raw = _base()
    raw["bindings"]["public"] = {"linear_project": "PUBLIC"}
    raw["do"][0]["read"]["input"]["project"] = "PRIVATE"
    pairs = validate_definition(raw).disclosure["acknowledgements_required"]
    assert [p["source"] for p in pairs] == [{"kind": "linear_project", "binding": None, "value": "PRIVATE"}]

    raw = _base()
    del raw["do"][0]["read"]["input"]["project"]
    disclosure = validate_definition(raw).disclosure
    assert disclosure["acknowledgements_required"] == [] and disclosure["blocked"]


def test_a_stored_definition_validates_and_updates_unchanged():
    first = validate_definition(_base())
    again = validate_definition(first.normalized)
    assert again.valid, [i.public() for i in again.errors]
    assert (again.normalized, again.digest) == (first.normalized, first.digest)

    multi = _base()
    _notify(multi)["approval"] = ["agent($bindings.reviewer)", "person"]
    stored = validate_definition(multi).normalized
    assert stored is not None
    assert validate_definition(stored).normalized == stored


def test_lifecycle_hooks_leave_an_ordinary_artifact_alone_without_postgres(monkeypatch):
    from src.workflows import lifecycle

    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    results = [
        lifecycle.refuse_delete_of_pinned_version("a", 1),
        lifecycle.refuse_purge_of_activated_workflow("a"),
        lifecycle.refuse_generic_publish("a"),
        lifecycle.pause_on_trash("a"),
        lifecycle.pause_on_trash_in(None, "a"),
        lifecycle.handover_in(None, "a", "u"),
    ]
    assert results == [None] * 5 + [{}]


def test_a_loop_variable_is_lexical_so_a_later_step_may_reuse_its_name():
    raw = _base()
    loop = {"max_iterations": 2, "in": "$assess.output.quotes", "as": "entry", "do": [{"x": {"by": "$entry"}}]}
    raw["do"].append({"again": {"for": loop}})
    raw["do"].append({"entry": {"by": "$assess.output.comment_ids"}})
    assert validate_definition(raw).valid


def test_every_shipped_example_validates_without_warnings(monkeypatch):
    monkeypatch.setattr(
        "app.switches.switch_value",
        lambda name: name == "agent_workflows",
    )
    from src.marketplace import _BUILTIN_CONTENT_DIR

    examples = sorted(
        (_BUILTIN_CONTENT_DIR / "plugins" / "workflow-designer" / "skills" / "workflow-designer" / "examples").glob(
            "*.yaml"
        )
    )
    assert examples
    for path in examples:
        raw = parse_definition_text(path.read_text(encoding="utf-8"))
        assert "$run.input" not in path.read_text(encoding="utf-8") or "form" in raw["trigger"], path.name
        result = validate_definition(raw)
        assert result.valid, (path.name, [i.public() for i in result.errors])
        assert result.warnings == [], (path.name, [i.public() for i in result.warnings])


def test_every_gallery_template_validates_without_warnings_in_a_known_department(monkeypatch):
    monkeypatch.setattr(
        "app.switches.switch_value",
        lambda name: (
            name
            in {
                "agent_workflows",
                "workflow_data_reads",
                "workflow_jira_actions",
                "workflow_email_send",
                "workflow_rework_loops",
                "workflow_web_reads",
            }
        ),
    )
    monkeypatch.setattr("app.instance_config.get_workflow_jira_actions_enabled", lambda: True, raising=False)
    from src.workflows.templates import DEPARTMENTS, TEMPLATE_ID, templates_dir
    from src.workflows.validator import supported_disclosure_pairs

    import yaml

    paths = sorted(templates_dir().glob("*.yaml"))
    assert 10 <= len(paths) <= 15
    for path in paths:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert TEMPLATE_ID.match(path.stem) and document["definition"]["workflow"] == path.stem, path.name
        assert document["template"]["department"] in DEPARTMENTS, path.name
        result = validate_definition(document["definition"])
        assert result.valid, (path.name, [i.public() for i in result.errors])
        assert result.warnings == [], (path.name, [i.public() for i in result.warnings])
        unsupported = [
            pair
            for pair in result.disclosure["blocked"]
            if (pair["source"]["kind"], pair["destination"]["kind"]) not in supported_disclosure_pairs()
        ]
        assert unsupported == [], (path.name, unsupported)


def test_a_bare_manual_trigger_is_accepted_and_normalized():
    raw = _base()
    raw["trigger"] = "manual"
    result = validate_definition(raw)
    assert result.valid, [i.public() for i in result.errors]
    assert result.normalized["trigger"] == {"manual": True}


def test_the_published_schema_admits_the_bare_manual_trigger():
    from jsonschema import Draft202012Validator

    from src.workflows.dsl import workflow_json_schema

    validator = Draft202012Validator(workflow_json_schema())
    raw = _base()
    raw["trigger"] = "manual"
    assert list(validator.iter_errors(raw)) == []
    raw["trigger"] = "weekly"
    assert list(validator.iter_errors(raw)) != []


def test_the_published_schema_refuses_what_the_validator_refuses():
    from jsonschema import Draft202012Validator

    from src.workflows.dsl import workflow_json_schema

    validator = Draft202012Validator(workflow_json_schema())
    assert list(validator.iter_errors(_base())) == []
    raw = _base()
    _notify(raw)["checks"] = [{"validate": "false"}]
    assert list(validator.iter_errors(raw)) != []
    raw = _base()
    _notify(raw)["approval"] = []
    assert list(validator.iter_errors(raw)) != []
    raw = _base()
    raw["do"].append(
        {"again": {"for": {"in": "$a.output.x", "while": "true", "max_iterations": 2, "do": [{"i": {"by": "$a"}}]}}}
    )
    assert list(validator.iter_errors(raw)) != []


def test_a_connection_binding_a_call_step_needs_is_not_reported_unused():
    raw = _base()
    raw["bindings"]["linear"] = {"connection": "x"}
    result = validate_definition(raw)
    assert "binding_unused" not in [w.code for w in result.warnings]


def test_the_shipped_linear_watch_example_validates_and_dedupes_before_the_agent():
    from src.marketplace import _BUILTIN_CONTENT_DIR

    example = _BUILTIN_CONTENT_DIR / "plugins" / "workflow-designer" / "skills" / "workflow-designer" / "examples"
    raw = parse_definition_text((example / "linear-watch.yaml").read_text(encoding="utf-8"))
    result = validate_definition(raw)
    assert result.valid, [i.public() for i in result.errors]
    assert result.warnings == []
    names = [next(iter(step)) for step in raw["do"]]
    assert names.index("fresh") < names.index("assess")


def _mail_definition(*, approval, to=None, cc=None) -> dict:
    step = {
        "action": "email.send",
        "input": {"to": to if to is not None else ["$bindings.partner"], "subject": "Hello", "body": "Hi there"},
        "approval": approval,
    }
    if cc is not None:
        step["input"]["cc"] = cc
    return {
        "workflow": "partner-note",
        "version": 1,
        "owner": "owner@example.com",
        "goal": "Send one note to a partner",
        "trigger": {"schedule": "every 3h"},
        "bindings": {
            "sender_person": {"person": "ann@example.com"},
            "partner": {"email": "p@example.com"},
            "other": {"email": "o@example.com"},
        },
        "do": [{"note": step}],
    }


def test_email_send_validates_with_the_sender_person_approving():
    raw = _mail_definition(approval=["agent($bindings.sender_person)", "person($bindings.sender_person)"])
    assert "approval_person_required" not in _codes(raw)
    raw = _mail_definition(approval="person($bindings.sender_person)", cc=["$bindings.other"])
    assert _codes(raw) == []


@pytest.mark.parametrize(
    ("approval", "to", "code"),
    [
        ("none", None, "approval_person_required"),
        ("person($bindings.partner)", None, "invalid_approval"),
        ("person($bindings.sender_person)", ["a@x.com"] * 6, "recipient_count"),
        ("person($bindings.sender_person)", [], "recipient_count"),
        ("person($bindings.sender_person)", ["$step.output.mail"], "destination_from_data"),
    ],
)
def test_email_send_refuses(approval, to, code):
    assert code in _codes(_mail_definition(approval=approval, to=to))


def test_email_send_without_the_senders_approval_says_so_by_name():
    issues = [
        i for i in validate_definition(_mail_definition(approval="none")).errors if i.code == "approval_person_required"
    ]
    assert [i.message for i in issues] == [
        "This email goes out in Sender person's name, so Sender person must approve it before it is sent"
    ]


def test_email_send_needs_a_sender_person_binding():
    raw = _mail_definition(approval="person($bindings.sender_person)")
    del raw["bindings"]["sender_person"]
    assert "sender_missing" in _codes(raw)


def test_an_address_in_to_and_cc_is_refused():
    raw = _mail_definition(approval="person($bindings.sender_person)", cc=["p@example.com"])
    assert "recipient_duplicate" in _codes(raw)


def _replies_definition(send_ref="$note.output"):
    raw = _mail_definition(approval="person($bindings.sender_person)", to=["$bindings.partner", "$bindings.other"])
    raw["do"].append({"replies": {"call": "email.find_replies", "input": {"send": send_ref}}})
    return raw


def test_find_replies_takes_the_output_of_an_email_send_step():
    assert _codes(_replies_definition()) == []


@pytest.mark.parametrize(
    "send_ref",
    ["$bindings.partner", "$note.output.message_id", "$missing.output", "plain text", "$run.id"],
)
def test_find_replies_refuses_anything_but_a_direct_send_reference(send_ref):
    assert "send_reference_invalid" in _codes(_replies_definition(send_ref))


def test_find_replies_refuses_a_step_that_is_not_an_email_send():
    raw = _replies_definition("$reader.output")
    raw["do"].insert(0, {"reader": {"agent": "writer-agent", "task": "x"}})
    assert "send_reference_invalid" in _codes(raw)


def test_reply_sources_are_the_recipients_of_the_referenced_send():
    from src.workflows.actions.disclosure import read_sources_of

    sources = read_sources_of(_replies_definition())
    assert sources == [
        {"kind": "email_reply", "value": "p@example.com"},
        {"kind": "email_reply", "value": "o@example.com"},
    ]


def test_an_agent_step_may_carry_its_own_dollar_bound_and_a_bad_one_is_refused():
    raw = _base()
    raw["do"][1]["assess"]["budget"] = {"usd": 1.5, "minutes": 5}
    assert _codes(raw) == []
    raw["do"][1]["assess"]["budget"] = {"usd": 0}
    assert "schema" in _codes(raw)


def test_a_workflow_budget_outside_the_storable_range_is_refused():
    for usd in (0, 1e-7, 1e30, 100000000):
        raw = _base()
        raw["budget"] = {"usd": usd}
        assert "schema" in _codes(raw)


def test_a_default_beside_switch_says_it_is_a_list_item():
    raw = _base()
    raw["do"][3]["route"]["default"] = "end"
    messages = [i.message for i in validate_definition(raw).errors]
    assert any("'default'" in m and "switch" in m for m in messages)


def test_readiness_is_red_when_a_step_bound_cannot_fit_the_run_budget():
    from src.workflows import readiness

    raw = _base()
    raw["budget"] = {"usd": 2}
    agents = {"linear-reviewer": {"agent_id": "a1", "digest": "d", "profile": {}}}
    run = readiness._Run("art", None)
    readiness._step_budget_checks(run, raw, agents)
    reds = [c for c in run.checks if c.code == "step_budget_exceeds_run"]
    assert {c.subject for c in reds} == {"read", "assess"}
    assert all(c.path == f"do.{c.subject}.budget" for c in reds)

    raw["do"][0]["read"]["budget"] = {"usd": 1}
    raw["do"][1]["assess"]["budget"] = {"usd": 1}
    run = readiness._Run("art", None)
    readiness._step_budget_checks(run, raw, agents)
    assert run.checks == []


def _email_check_statuses(monkeypatch, *, reads_replies: bool, template: str) -> dict[str, list[str]]:
    from app.auth import _common
    from src.workflows import definition_view as view
    from src.workflows import readiness, rights
    from src.workflows import reply_mailbox as rm
    from src.workflows import sender_identity as si

    used = {si.SEND_CONTRACT, si.REPLIES_CONTRACT} if reads_replies else {si.SEND_CONTRACT}
    monkeypatch.setattr(view, "used_contracts", lambda d: used)
    monkeypatch.setattr("app.switches.switch_value", lambda s: True)
    monkeypatch.setattr(_common, "smtp_configured", lambda: True)
    monkeypatch.setattr(_common, "smtp_settings", lambda: type("S", (), {"insecure_login": False})())
    monkeypatch.setattr(rm, "reply_address_template", lambda: template)
    monkeypatch.setattr(rm, "trusted_authserv_id", lambda: "mx")
    monkeypatch.setattr(rm, "load_secret", lambda: None)
    monkeypatch.setattr(si, "sender_email", lambda d: "gone@example.com")
    monkeypatch.setattr(rights, "user_by_email", lambda e: {"id": "u1"})
    monkeypatch.setattr(rights, "user_is_active", lambda u: False)
    run = readiness._Run("art", None)
    readiness._email_checks(run, readiness.ReadinessReport("art", 1, None, False, None), {}, "owner", None, False)
    statuses: dict[str, list[str]] = {}
    for check in run.checks:
        statuses.setdefault(check.status, []).append(check.code)
    return statuses


def test_an_inactive_sender_still_reports_the_reply_template_once(monkeypatch):
    reds = _email_check_statuses(monkeypatch, reads_replies=True, template="replies@example.com")["red"]
    assert reds.count("replies_template_invalid") == 1
    assert "sender_inactive" in reds


@pytest.mark.parametrize(
    ("reads_replies", "template", "status", "code"),
    [
        (False, "", "ok", "replies_not_received"),
        (False, "replies@example.com", "red", "replies_template_invalid"),
        (True, "", "red", "replies_template_invalid"),
    ],
)
def test_an_unset_reply_template_blocks_only_a_workflow_that_reads_replies(
    monkeypatch, reads_replies, template, status, code
):
    statuses = _email_check_statuses(monkeypatch, reads_replies=reads_replies, template=template)
    assert code in statuses.get(status, [])
    if status == "ok":
        assert not any(c.startswith("replies_") for c in statuses.get("red", []))


def test_a_raised_agent_budget_above_the_run_budget_is_red():
    from src.workflows import readiness

    raw = _base()
    raw["budget"] = {"usd": 2}
    agents = {"linear-reviewer": {"agent_id": "a1", "digest": "d", "profile": {"run_budget_usd": 1}}}
    run = readiness._Run("art", None)
    readiness._step_budget_checks(run, raw, agents)
    assert run.checks == []
    agents["linear-reviewer"]["profile"] = {"run_budget_usd": 10}
    run = readiness._Run("art", None)
    readiness._step_budget_checks(run, raw, agents)
    assert {c.subject for c in run.checks} == {"read", "assess"}


def _phone_definition(*, approval="person($bindings.approver)", to="$bindings.branch_head", **over) -> dict:
    step_input = {
        "to": to,
        "agent": "$bindings.caller",
        "questions": ["When do you open?"],
        "brief": "Ask about opening hours.",
        "language": "en",
    }
    step_input.update(over)
    return {
        "workflow": "branch-call",
        "version": 1,
        "owner": "owner@example.com",
        "goal": "Ask the branch head one question",
        "trigger": {"schedule": "every 3h"},
        "bindings": {
            "approver": {"person": "ann@example.com"},
            "branch_head": {"phone": "+420000000002"},
            "caller": {"agent": "scout"},
        },
        "do": [{"call": {"action": "phone.call", "input": step_input, "approval": approval}}],
    }


@pytest.fixture
def phone_on(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "voice_calls")


def test_phone_call_is_unknown_while_voice_calls_are_off():
    assert "unknown_action" in _codes(_phone_definition())


def test_phone_call_validates_with_a_person_approving(phone_on):
    assert _codes(_phone_definition()) == []
    assert _codes(_phone_definition(approval=["agent($bindings.caller)", "person($bindings.approver)"])) == []


@pytest.mark.parametrize("approval", ["none", "agent", "agent($bindings.approver)"])
def test_phone_call_without_a_person_approval_is_refused(phone_on, approval):
    assert "approval_person_required" in _codes(_phone_definition(approval=approval))


def test_phone_call_refuses_an_unconditional_escape_to_an_agent(phone_on):
    assert "invalid_approval" in _codes(_phone_definition(approval="agent($bindings.approver) or person"))


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"to": "+420000000002"}, "destination_not_bound"),
        ({"to": "$bindings.approver"}, "destination_not_bound"),
        ({"to": "$step.output.number"}, "destination_from_data"),
        ({"questions": []}, "phone_questions"),
        ({"questions": ["q"] * 6}, "phone_questions"),
        ({"language": "de"}, "phone_language"),
        ({"agent": "scout"}, "phone_agent_binding"),
        ({"agent": "$bindings.branch_head"}, "phone_agent_binding"),
    ],
)
def test_phone_call_refuses(phone_on, over, code):
    assert code in _codes(_phone_definition(**over))


def test_a_phone_binding_must_be_an_e164_number(phone_on):
    raw = _phone_definition()
    raw["bindings"]["branch_head"] = {"phone": "0600 111 222"}
    assert "invalid_binding" in _codes(raw)


def test_data_read_from_linear_may_reach_a_phone_with_voice_calls_on(phone_on):
    from src.workflows.validator import supported_disclosure_pairs

    assert ("linear_project", "phone") in supported_disclosure_pairs()


def test_phone_call_is_refused_inside_a_rework_block(phone_on):
    raw = _phone_definition()
    raw["do"] = [{"round": {"rework": {"max_repeats": 2, "do": [raw["do"][0]]}}}]
    assert "phone_in_rework" in _codes(raw)


def test_the_jira_event_trigger_validates_and_refuses_a_bad_site_or_project():
    event = {"jira": "issue_created", "site": "acme.atlassian.net", "project": "SUP"}
    good = {**_base(), "trigger": {"event": event}}
    assert _codes(good) == []
    assert validate_definition(good).normalized["trigger"] == {"event": event}
    for bad in (
        {**event, "site": "acme.example.com"},
        {**event, "site": "acme.atlassian.net\n"},
        {**event, "project": "SUP\n"},
        {**event, "site": "$bindings.site"},
        {**event, "project": "sup"},
        {**event, "project": "SUP/Bug"},
        {**event, "jira": "issue_updated"},
        {"jira": "issue_created", "site": "acme.atlassian.net"},
    ):
        assert _codes({**_base(), "trigger": {"event": bad}}) != [], bad


def _with_role_human(address: str) -> dict:
    raw = _base()
    raw["bindings"]["lead"] = {"role": address}
    raw["do"].append({"sign_off": {"human": "$bindings.lead", "task": "Is the plan fine?"}})
    return raw


def test_a_role_binding_may_stand_where_a_person_answers_a_human_step(monkeypatch):
    monkeypatch.setattr("src.people.switch.people_enabled", lambda: True)
    ok = validate_definition(_with_role_human("lead:Finance / Controlling"))
    assert ok.valid, [i.public() for i in ok.errors]
    assert _codes(_with_role_human("boss:Finance")) == ["invalid_binding"]
    monkeypatch.setattr("src.people.switch.people_enabled", lambda: False)
    assert _codes(_with_role_human("lead:Finance")) == ["invalid_binding"]


def _ask_starter(**extra) -> dict:
    raw = _base()
    raw["do"].append({"pick": {"human": "$run.starter", "task": "Fox or Jetta?", **extra}})
    return raw


def test_a_human_step_may_ask_whoever_started_the_run_with_a_person_to_fall_back_on():
    plain = validate_definition(_ask_starter())
    assert plain.valid, [i.public() for i in plain.errors]
    with_fallback = validate_definition(_ask_starter(fallback="$bindings.lead"))
    assert with_fallback.valid, [i.public() for i in with_fallback.errors]
    assert with_fallback.normalized["do"][-1]["pick"]["fallback"] == "$bindings.lead"
    assert with_fallback.digest != plain.digest
    assert _codes(_ask_starter(fallback="$bindings.channel")) == ["invalid_fallback"]
    named = _base()
    named["do"].append({"pick": {"human": "$bindings.lead", "fallback": "$bindings.lead"}})
    assert _codes(named) == ["invalid_fallback"]


def test_a_human_step_with_no_answer_has_no_answer_fields_and_nothing_to_read_later():
    told = _ask_starter()
    told["do"][-1]["pick"]["answer"] = "none"
    result = validate_definition(told)
    assert result.valid, [i.public() for i in result.errors]
    assert result.normalized["do"][-1]["pick"]["answer"] == "none"
    with_fields = _ask_starter()
    with_fields["do"][-1]["pick"].update(answer="none", output_schema={"ok": "bool"})
    assert _codes(with_fields) == ["invalid_answer"]
    read_later = _ask_starter()
    read_later["do"][-1]["pick"]["answer"] = "none"
    read_later["do"].append({"again": {"human": "$bindings.lead", "task": "You said $pick.output.answer"}})
    assert _codes(read_later) == ["unknown_output_field"]


def test_a_human_step_escalates_to_the_manager_or_a_person_and_never_without_an_answer():
    asked = _ask_starter()
    asked["do"][-1]["pick"]["escalate"] = {"after_hours": 24, "to": "manager"}
    result = validate_definition(asked)
    assert result.valid, [i.public() for i in result.errors]
    assert result.normalized["do"][-1]["pick"]["escalate"] == {"after_hours": 24, "to": "manager", "mode": "add"}
    named = _ask_starter()
    named["do"][-1]["pick"]["escalate"] = {"after_hours": 1, "to": "$bindings.lead", "mode": "hand_over"}
    assert validate_definition(named).valid
    to_nobody = _ask_starter()
    to_nobody["do"][-1]["pick"]["escalate"] = {"after_hours": 24, "to": "$bindings.missing"}
    assert _codes(to_nobody) == ["invalid_escalate"]
    told = _ask_starter()
    told["do"][-1]["pick"].update(answer="none", escalate={"after_hours": 24, "to": "manager"})
    assert _codes(told) == ["invalid_escalate"]
    too_long = _ask_starter()
    too_long["do"][-1]["pick"]["escalate"] = {"after_hours": 721, "to": "manager"}
    assert _codes(too_long) == ["schema"]


def test_an_approval_cannot_go_to_whoever_started_the_run():
    raw = _base()
    _notify(raw)["approval"] = "person($run.starter)"
    refused = [i.message for i in validate_definition(raw).errors if i.code == "invalid_approval"]
    assert len(refused) == 1 and "the person who started a run cannot approve its actions" in refused[0]


def _post(text: str) -> dict:
    return {
        "post": {
            "call": "slack.post_message",
            "input": {"channel": "$bindings.channel", "text": text},
            "approval": "none",
        }
    }


def test_reading_outside_content_makes_every_outside_write_need_a_person(phone_on):
    raw = _base()
    _notify(raw)["approval"] = "agent($bindings.reviewer)"
    issues = validate_definition(raw).errors
    assert [i.code for i in issues] == ["outside_write_needs_person"]
    assert "Linear issues and comments" in issues[0].message
    assert "could tell an agent what to do" in issues[0].message

    phone = _phone_definition()
    phone["bindings"]["channel"] = {"slack_channel": "#branches"}
    phone["do"].append(_post("The branch was called"))
    assert _codes(phone) == ["outside_write_needs_person"]

    hook = {
        "workflow": "hook-post",
        "goal": "Post each order that arrives",
        "trigger": {"webhook": True},
        "bindings": {"channel": {"slack_channel": "#orders"}},
        "do": [_post("New order: $run.input.order")],
    }
    assert _codes(hook) == ["outside_write_needs_person"]
    hook["do"] = [_post("A new order arrived")]
    assert _codes(hook) == []

    digest = {
        "workflow": "channel-digest",
        "goal": "Pass on what a channel said",
        "bindings": {
            "source": {"slack_channel": "#support"},
            "channel": {"slack_channel": "#digest"},
            "approver": {"person": "ann@example.com"},
        },
        "do": [
            {
                "read": {
                    "call": "slack.read_messages",
                    "input": {"channel": "$bindings.source", "since": "$run.previous_success"},
                }
            },
            _post("$read.output.text"),
        ],
    }
    issues = validate_definition(digest).errors
    assert [i.code for i in issues] == ["outside_write_needs_person"] and "Slack messages" in issues[0].message
    digest["do"][1]["post"]["approval"] = "person($bindings.approver)"
    pairs = validate_definition(digest).disclosure["acknowledgements_required"]
    assert [(p["source"]["binding"], p["destination"]["binding"]) for p in pairs] == [("source", "channel")]


def _title_every_step(steps: list, kinds: set) -> None:
    for item in steps:
        ((name, body),) = item.items()
        kinds.update(k for k in ("agent", "call", "action", "by", "switch", "for") if k in body)
        body["title"] = f"Step {name}"
        if "switch" in body:
            for case in body["switch"]:
                if isinstance(case.get("do"), list):
                    _title_every_step(case["do"], kinds)
        if "for" in body:
            _title_every_step(body["for"]["do"], kinds)


def test_a_title_is_accepted_on_every_kind_and_kept_in_the_normalized_form():
    raw = _base()
    raw["do"].append(
        {"again": {"for": {"max_iterations": 2, "in": "$assess.output.quotes", "do": [{"x": {"by": "$item"}}]}}}
    )
    kinds: set = set()
    _title_every_step(raw["do"], kinds)
    assert {"agent", "action", "by", "switch", "for"} <= kinds
    result = validate_definition(raw)
    assert result.valid, [i.public() for i in result.errors]
    assert result.normalized["do"][0]["read"]["title"] == "Step read"
    assert result.normalized["do"][3]["route"]["title"] == "Step route"


@pytest.mark.parametrize("title", ["", "   ", "x" * 81])
def test_a_blank_or_long_title_is_refused(title):
    raw = _base()
    raw["do"][0]["read"]["title"] = title
    assert _codes(raw) == ["step_title_invalid"]


def test_a_definition_without_titles_keeps_its_digest():
    plain = validate_definition(_base())
    titled = _base()
    titled["do"][0]["read"]["title"] = "Read comments"
    assert "title" not in plain.normalized["do"][0]["read"]
    assert validate_definition(titled).digest != plain.digest


def test_an_empty_required_field_is_named_in_plain_words():
    result = validate_definition(
        {"workflow": "w", "goal": "g", "trigger": "manual", "do": [{"ask": {"human": "", "task": ""}}]}
    )
    messages = {issue.path: issue.message for issue in result.errors}
    assert messages == {
        "do[0].ask.human": "Pick the person who answers this step",
        "do[0].ask.task": "Say what this step does",
    }


@pytest.mark.parametrize(
    ("trigger", "path", "message"),
    [
        ({"schedule": ""}, "trigger.schedule", "Write when it runs, for example every 3h or cron 0 8 * * 1-5"),
        (
            {"schedule": "every 3h " + "x" * 100},
            "trigger.schedule",
            "Write when it runs in at most 100 characters, for example every 3h",
        ),
        ({"webhook": False}, "trigger.webhook", "A webhook start is written as webhook: true"),
        ({"manual": 1}, "trigger.manual", "A manual start is written as manual: true"),
        (
            {"event": {"jira": "issue_created"}},
            "trigger.event",
            "A Jira event names jira: issue_created, the site (name.atlassian.net) and the project key",
        ),
        (
            {"form": {"fields": {}}},
            "trigger.form",
            "A start form lists 1 to 20 fields, and who may submit it as $bindings.<name> of people",
        ),
        (
            {},
            "trigger",
            "Choose how a run starts: by hand, on a schedule, from a webhook, on a Jira event or from a start form",
        ),
        (
            "weekly",
            "trigger",
            "Choose how a run starts: by hand, on a schedule, from a webhook, on a Jira event or from a start form",
        ),
        (
            {"schedule": "every 3h", "webhook": True},
            "trigger",
            "A run starts one way: keep one of schedule and webhook",
        ),
        (
            {"timezone": "Europe/Prague"},
            "trigger.timezone",
            "A time zone goes with a schedule: add schedule, or remove timezone",
        ),
        (
            {"schedule": "cron 0 7 * * *", "timezone": ""},
            "trigger.timezone",
            "Name the time zone as the tz database does, for example Europe/Prague",
        ),
    ],
)
def test_a_trigger_of_the_wrong_shape_is_named_in_plain_words(trigger, path, message):
    raw = _base()
    raw["trigger"] = trigger
    messages = {issue.path: issue.message for issue in validate_definition(raw).errors}
    assert messages == {path: message}


def _nested_agent(kind: str) -> dict:
    bare = {"agent": "$bindings.reviewer", "task": "judge"}
    nested = {
        "fork": {"fork": {"left": dict(bare), "right": dict(bare)}},
        "do": {"do": [{"inner": dict(bare)}]},
        "for": {"for": {"in": "$assess.output.quotes", "max_iterations": 2, "do": [{"inner": dict(bare)}]}},
        "switch": {"switch": [{"when": "true", "do": [{"inner": dict(bare)}]}, {"default": "end"}]},
        "rework": {"rework": {"max_repeats": 2, "do": [{"inner": dict(bare)}]}},
    }[kind]
    raw = _base()
    raw["do"] = [{"group": nested}]
    return raw


@pytest.mark.parametrize("kind", ["fork", "do", "for", "switch", "rework"])
def test_an_agent_step_without_output_fields_is_refused_wherever_it_is_nested(kind):
    raw = _nested_agent(kind)
    issues = [i for i in validate_definition(raw).errors if i.code == "agent_output_missing"]
    assert issues and issues[0].message.startswith("Agent step ")
    assert issues[0].message.endswith("needs output fields: say what it answers with.")
    assert issues[0].path.startswith("do[0].group")
