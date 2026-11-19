from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.workflows.engine.deterministic import Scripted
from src.workflows.engine.executors import SendResult, StepFailed
from src.workflows.engine.rerun import start_rerun
from src.workflows.engine.runs import RunRefused
from tests.db_pg.test_workflows_engine_pg import _artifacts_env, _claim_authority_is_not_under_test, _drive, _root
from tests.db_pg.test_workflows_engine_pg import _save, _steps, svc
from tests.db_pg.test_workflows_pg import OTHER, OWNER

pytestmark = pytest.mark.pg_only

__all__ = ["_artifacts_env", "_claim_authority_is_not_under_test", "svc"]

FORKED = """
workflow: rerun-demo
goal: "Finish what a failed run left"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
  channel: {slack_channel: "#alerts"}
do:
  - both:
      fork:
        tell:
          call: slack.post_message
          input: {channel: $bindings.channel, text: "started"}
          approval: none
        draft: {agent: $bindings.reviewer, task: "draft", output_schema: {ok: bool}}
  - publish: {agent: $bindings.reviewer, task: "publish", output_schema: {ok: bool}}
"""


def _rerun(source: str, by: str = OWNER) -> dict:
    return start_rerun(user={"id": by}, caller_user_id=by, run_id=source)


def _refusal(source: str, by: str = OWNER) -> RunRefused:
    with pytest.raises(RunRefused) as caught:
        _rerun(source, by)
    return caught.value


def test_a_rerun_takes_over_the_finished_branch_and_runs_the_failed_step_once(svc):
    _, activation = _save(svc, FORKED)
    source = _root(activation)
    first = Scripted(outputs={"publish": {"ok": True}}, steps={"draft": [StepFailed("model down")]})
    assert _drive(source, first).state == "failed"
    assert [name for name, _ in first.delivered] == ["tell"]

    rerun = _rerun(source)
    assert (rerun["mode"], rerun["trigger_kind"], rerun["rerun_of_run_id"]) == ("live", "rerun", source)
    assert {step["step_path"] for step in rerun["takes_over"]} == {"tell"}

    second = Scripted(outputs={"draft": {"ok": True}, "publish": {"ok": True}})
    assert _drive(rerun["id"], second).state == "succeeded"
    assert second.delivered == []
    steps = _steps(rerun["id"])
    assert steps["tell"]["decision"] == {"taken_over": True, "from_run": source}
    assert steps["tell"]["output"] == _steps(source)["tell"]["output"]
    assert [name for kind, name, _ in second.calls if kind == "run"] == ["draft", "publish"]

    assert _refusal(source).code == "already_rerun"
    assert _refusal(source).run_id == rerun["id"]
    assert _refusal(rerun["id"]).code == "not_failed"


@pytest.mark.parametrize(("outcome", "sent_again"), [("accepted", []), ("not_sent", ["tell"])])
def test_a_rerun_takes_over_a_send_settled_as_sent_after_the_run_failed(svc, outcome, sent_again):
    from src.repositories import workflow_engine_repo
    from src.workflows import reconcile

    _, activation = _save(svc, FORKED)
    source = _root(activation)
    first = Scripted(
        sends={"tell": [SendResult("unknown", output={"ts": "1.2"}, provider_ref="slack-1", error="timeout")]},
        steps={"draft": [StepFailed("model down")]},
    )
    assert _drive(source, first).state == "failed"
    assert _refusal(source).code == "source_in_flight"
    (unknown,) = workflow_engine_repo().invocations_for_root(source)
    reconcile.reconcile_invocation(
        user_id=OWNER, run_id=source, invocation_id=unknown["id"], outcome=outcome, note=None
    )

    rerun = _rerun(source)
    second = Scripted(outputs={"draft": {"ok": True}, "publish": {"ok": True}})
    assert _drive(rerun["id"], second).state == "succeeded"
    assert [name for name, _ in second.delivered] == sent_again
    assert ({step["step_path"] for step in rerun["takes_over"]} == {"tell"}) is (outcome == "accepted")
    if outcome == "accepted":
        tell = _steps(rerun["id"])["tell"]
        assert (tell["state"], tell["output"]) == ("succeeded", {"ts": "1.2", "ref": "slack-1"})
        assert tell["decision"]["taken_over"] is True


def test_a_rerun_waits_for_what_is_in_flight_and_tells_the_owner_about_a_deputy(svc, pg_engine):
    from src.repositories import workflow_authority_repo
    from src.workflows import operators

    saved, activation = _save(svc, FORKED)
    source = _root(activation)
    assert _drive(source, Scripted(steps={"draft": [StepFailed("model down")]})).state == "failed"
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_invocations SET state = 'outcome_unknown' WHERE root_run_id = :r"), {"r": source}
        )
    assert _refusal(source).code == "source_in_flight"
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_invocations SET state = 'succeeded' WHERE root_run_id = :r"), {"r": source}
        )

    assert _refusal(source, OTHER).code in ("not_allowed", "insufficient_level", "run_not_found")
    operators.set_deputy(
        owner_user_id=OWNER,
        artifact_id=saved["artifact_id"],
        deputy_user_id=OTHER,
        ends_at=datetime.now(UTC) + timedelta(days=3),
    )
    rerun = _rerun(source, OTHER)
    assert rerun["initiator_user_id"] == OTHER and rerun["owner_user_id"] == OWNER
    events = workflow_authority_repo().deputy_events(saved["artifact_id"])
    assert [(e["action"], e["run_id"], e["detail"]) for e in events] == [
        ("rerun_failed", rerun["id"], {"source_run_id": source})
    ]
