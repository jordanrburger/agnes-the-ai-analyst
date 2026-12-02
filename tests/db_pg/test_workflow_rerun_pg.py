from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.workflows.engine.deterministic import Scripted, SimulatedCrash
from src.workflows.engine.executors import AsyncObservation, SendResult, StepFailed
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


EMAILED = """
workflow: rerun-email
goal: "Read the replies to a note a failed run sent"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
  partner: {email: "p@example.com"}
  sender_person: {person: "wf-owner@example.com"}
do:
  - both:
      fork:
        note:
          action: email.send
          input: {to: [$bindings.partner], subject: "Hello", body: "Hi there"}
          approval: person($bindings.sender_person)
        draft: {agent: $bindings.reviewer, task: "draft", output_schema: {ok: bool}}
  - publish: {agent: $bindings.reviewer, task: "publish", output_schema: {ok: bool}}
"""

MESSAGE_ID = "<wf-" + "a" * 32 + "@agnes.invalid>"
SEND_RECORD = {
    "message_id": MESSAGE_ID,
    "reply_address": "agnes-replies+abcdefghijklmnopqrst@agnes.invalid",
    "mailbox": "bot@imap.agnes.invalid",
    "recipients": ["p@example.com"],
    "send_started_at": "2026-11-19T12:00:00+00:00",
}


class RecordedSend(Scripted):
    def send(self, ctx, plan, attempt):
        from src.workflows.actions import email

        email.persist_send_record(ctx, SEND_RECORD)
        return super().send(ctx, plan, attempt)


PHONED = """
workflow: rerun-call
goal: "Ask the branch head again after a failed run"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
  approver: {person: "wf-owner@example.com"}
  branch_head: {phone: "+420000000002"}
  caller: {agent: scout}
do:
  - ring:
      action: phone.call
      input:
        to: $bindings.branch_head
        agent: $bindings.caller
        questions: ["When do you open?"]
        brief: "Ask about opening hours."
        language: en
      approval: person($bindings.approver)
  - publish: {agent: $bindings.reviewer, task: "publish", output_schema: {ok: bool}}
"""

ANSWERED = {
    "call_id": "c2",
    "outcome": "answered",
    "quotes": [],
    "processing_failed": False,
    "placement_uncertain": False,
}


class ObservedCall(Scripted):
    def observe(self, ctx, plan):
        return AsyncObservation("done", output=dict(self.outputs.get(ctx.step_name, {})))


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


@pytest.mark.parametrize(
    ("outcome", "answer", "taken"),
    [
        ("accepted", {"output": {"ts": "1.2"}, "provider_ref": "slack-1"}, {"ts": "1.2", "ref": "slack-1"}),
        ("accepted", {}, {}),
        ("not_sent", {}, None),
    ],
)
def test_a_rerun_takes_over_a_send_settled_as_sent_after_the_run_failed(svc, outcome, answer, taken):
    from src.repositories import workflow_engine_repo
    from src.workflows import reconcile

    _, activation = _save(svc, FORKED)
    source = _root(activation)
    first = Scripted(
        sends={"tell": [SendResult("unknown", error="timeout", **answer)]},
        steps={"draft": [StepFailed("model down")]},
    )
    assert _drive(source, first).state == "failed"
    assert [name for kind, name, _ in first.calls if kind == "send"] == ["tell"]
    assert _refusal(source).code == "source_in_flight"
    (unknown,) = workflow_engine_repo().invocations_for_root(source)
    reconcile.reconcile_invocation(
        user_id=OWNER, run_id=source, invocation_id=unknown["id"], outcome=outcome, note=None
    )

    rerun = _rerun(source)
    second = Scripted(outputs={"draft": {"ok": True}, "publish": {"ok": True}})
    assert _drive(rerun["id"], second).state == "succeeded"
    assert [name for kind, name, _ in second.calls if kind == "send"] == ([] if taken is not None else ["tell"])
    assert [step["step_path"] for step in rerun["takes_over"]] == (["tell"] if taken is not None else [])
    if taken is not None:
        tell = _steps(rerun["id"])["tell"]
        assert (tell["state"], tell["output"], tell["decision"]["taken_over"]) == ("succeeded", taken, True)


def test_the_replies_to_an_email_a_rerun_took_over_stay_readable(svc):
    from src.repositories import workflow_engine_repo
    from src.workflows.actions import email

    _, activation = _save(svc, EMAILED)
    source = _root(activation)
    sent = {"ref": MESSAGE_ID, "message_id": MESSAGE_ID, "recipients": ["p@example.com"]}
    first = RecordedSend(outputs={"note": sent, "draft": {"ok": True}}, steps={"publish": [StepFailed("model down")]})
    assert _drive(source, first).state == "failed"

    rerun = _rerun(source)
    second = Scripted(outputs={"publish": {"ok": True}})
    assert _drive(rerun["id"], second).state == "succeeded"
    assert second.delivered == []
    note = _steps(rerun["id"])["note"]
    assert note["decision"]["taken_over"] is True
    record = email.resolve_send(
        workflow_engine_repo().steps_for_root(rerun["id"]),
        run_id=rerun["id"],
        branch="",
        iteration=0,
        step_name="note",
        rendered=note["output"],
        mode="live",
    )
    assert (record.message_id, record.reply_address) == (MESSAGE_ID, SEND_RECORD["reply_address"])


def test_an_email_settled_as_sent_after_its_worker_died_keeps_its_replies_readable(svc):
    from src.repositories import workflow_engine_repo
    from src.workflows import reconcile
    from src.workflows.actions import email

    _, activation = _save(svc, EMAILED)
    source = _root(activation)
    first = RecordedSend(sends={"note": [SimulatedCrash()]}, steps={"draft": [StepFailed("model down")]})
    with pytest.raises(SimulatedCrash):
        _drive(source, first)
    assert _drive(source, first).state == "failed"
    (lost,) = workflow_engine_repo().invocations_for_root(source)
    assert lost["state"] == "outcome_unknown" and lost["receipts"][-1]["provider_ref"] is None
    reconcile.reconcile_invocation(
        user_id=OWNER, run_id=source, invocation_id=lost["id"], outcome="accepted", note=None
    )

    rerun = _rerun(source)
    second = Scripted(outputs={"draft": {"ok": True}, "publish": {"ok": True}})
    assert _drive(rerun["id"], second).state == "succeeded"
    assert second.delivered == []
    note = _steps(rerun["id"])["note"]
    record = email.resolve_send(
        workflow_engine_repo().steps_for_root(rerun["id"]),
        run_id=rerun["id"],
        branch="",
        iteration=0,
        step_name="note",
        rendered=note["output"],
        mode="live",
    )
    assert (record.message_id, note["output"]["ref"]) == (MESSAGE_ID, MESSAGE_ID)


def test_a_call_settled_as_placed_whose_result_failed_its_step_is_placed_again(svc, monkeypatch):
    from app import switches
    from src.repositories import workflow_engine_repo
    from src.workflows import reconcile

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "voice_calls" or real(name))
    _, activation = _save(svc, PHONED)
    source = _root(activation)
    first = ObservedCall(sends={"ring": [SendResult("unknown", error="timeout")]}, outputs={"ring": {"call_id": "c1"}})
    assert _drive(source, first).state == "outcome_unknown"
    (placed,) = workflow_engine_repo().invocations_for_root(source)
    reconcile.reconcile_invocation(
        user_id=OWNER, run_id=source, invocation_id=placed["id"], outcome="accepted", note=None
    )
    assert _drive(source, first).state == "failed"
    assert "invalid output" in _steps(source)["ring"]["decision"]["error"]

    rerun = _rerun(source)
    assert rerun["takes_over"] == []
    second = ObservedCall(outputs={"ring": ANSWERED, "publish": {"ok": True}})
    assert _drive(rerun["id"], second).state == "succeeded"
    assert [name for name, _ in second.delivered] == ["ring"]
    assert _steps(rerun["id"])["ring"]["output"] == ANSWERED


def test_retention_keeps_the_first_run_of_a_rerun_chain_while_a_later_rerun_exists(svc, pg_engine, monkeypatch):
    from src.repositories import workflow_retention_pg, workflow_retention_repo, workflow_runs_repo

    _, activation = _save(svc, FORKED)
    first = _root(activation)
    assert _drive(first, Scripted(steps={"draft": [StepFailed("model down")]})).state == "failed"
    second = _rerun(first)["id"]
    assert _drive(second, Scripted(steps={"draft": [StepFailed("still down")]})).state == "failed"
    third = _rerun(second)["id"]
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE workflow_runs SET finished_at = now() - interval '40 days' "
                "WHERE root_run_id = ANY(CAST(:ids AS VARCHAR[]))"
            ),
            {"ids": [first, second]},
        )
        conn.execute(sa.text("UPDATE workflow_watch_items SET handled_at = now()"))
    monkeypatch.setattr(workflow_retention_pg, "KEEP_NEWEST_PER_WORKFLOW", 1)
    pruned = workflow_retention_repo().prune_finished_runs(
        all_before=datetime.now(UTC) - timedelta(days=30),
        instance_before=None,
        instance_owner_id=None,
        audit_before=None,
    )
    assert pruned == 0
    runs = workflow_runs_repo()
    assert runs.get(first) is not None
    assert (runs.get(second)["rerun_of_run_id"], runs.get(third)["rerun_of_run_id"]) == (first, second)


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
