from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa

from src.workflows import approvals as A
from src.workflows.engine.deterministic import Scripted, ScriptedGate, SimulatedCrash
from src.workflows.engine.executors import ApprovalState, SendResult, StepDone, StepWaiting
from tests.db_pg import test_workflows_engine_pg as engine_tests
from tests.db_pg.test_workflows_engine_pg import OTHER, OWNER, _drive, _root, _save, _state, _tick

svc = engine_tests.svc
_artifacts_env = engine_tests._artifacts_env
_claim_authority_is_not_under_test = engine_tests._claim_authority_is_not_under_test

pytestmark = pytest.mark.pg_only

HEAD = """
workflow: rework-demo
goal: "A reviewed note reaches the channel once"
trigger: {manual: true}
bindings:
  writer: {agent: writer}
  reviewer: {agent: reviewer}
  boss: {person: wf-other}
  channel: {slack_channel: "#notes"}
  other: {slack_channel: "#more"}
  brief: {artifact: art_brief}
"""

SIMPLE = (
    HEAD
    + """
do:
  - round:
      rework:
        max_repeats: 2
        do:
          - draft:
              agent: $bindings.writer
              task: "write; feedback: $rework.feedback.reason"
              output_schema: {text: string}
          - post:
              call: slack.post_message
              input: {channel: $bindings.channel, text: $draft.output.text}
              approval: person($bindings.boss)
"""
)

TWO_WRITES = (
    HEAD
    + """
do:
  - round:
      rework:
        max_repeats: 2
        do:
          - draft:
              agent: $bindings.writer
              task: "write"
              output_schema: {text: string}
          - first:
              call: slack.post_message
              input: {channel: $bindings.channel, text: $draft.output.text}
              approval: person($bindings.boss)
          - second:
              call: slack.post_message
              input: {channel: $bindings.other, text: "second"}
              approval: person($bindings.boss)
"""
)

REPEATABLE = (
    HEAD
    + """
do:
  - round:
      rework:
        max_repeats: 2
        do:
          - draft:
              agent: $bindings.writer
              task: "write"
              output_schema: {text: string}
          - publish:
              call: artifact.update
              input: {artifact: $bindings.brief, markdown: $draft.output.text}
              approval: none
          - post:
              call: slack.post_message
              input: {channel: $bindings.channel, text: $draft.output.text}
              approval: person($bindings.boss)
"""
)

FORKED = (
    HEAD
    + """
do:
  - round:
      rework:
        max_repeats: 2
        do:
          - gather:
              fork:
                think: {agent: $bindings.writer, task: "think", output_schema: {ok: bool}}
                post_a:
                  call: slack.post_message
                  input: {channel: $bindings.channel, text: "a"}
                  approval: person($bindings.boss)
                post_b:
                  call: slack.post_message
                  input: {channel: $bindings.other, text: "b"}
                  approval: person($bindings.boss)
"""
)

ESCALATING = SIMPLE.replace(
    "approval: person($bindings.boss)", "approval: agent($bindings.reviewer) or person($bindings.boss)"
)


@dataclass
class Recording(Scripted):
    tasks: list[tuple[str, int, Any]] = field(default_factory=list)
    feedback: list[Any] = field(default_factory=list)
    inputs: list[Any] = field(default_factory=list)
    stopped: dict[str, bool] = field(default_factory=dict)

    def run(self, ctx):
        self.tasks.append((ctx.step_name, ctx.iteration, ctx.resolved.get("task")))
        self.feedback.append(ctx.resolved.get("task_values"))
        self.inputs.append((ctx.step_name, ctx.iteration, ctx.resolved.get("input")))
        return super().run(ctx)

    def confirm_stopped(self, ctx):
        return self.stopped.get(ctx.step_name, True)


@pytest.fixture(autouse=True)
def _switches(monkeypatch):
    monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: True)
    monkeypatch.setattr("app.instance_config.get_agent_workflows_works", lambda: True)


def _rows(root: str) -> list[dict]:
    from src.repositories import workflow_engine_repo

    return workflow_engine_repo().steps_for_root(root)


def _step_rows(root: str, path: str) -> list[dict]:
    return sorted((r for r in _rows(root) if r["step_path"] == path), key=lambda r: r["iteration"])


def _query(sql: str, **params) -> list[dict]:
    from src.repositories import workflow_engine_repo

    with workflow_engine_repo().engine.connect() as conn:
        return [dict(r) for r in conn.execute(sa.text(sql), params).mappings()]


def _execute(sql: str, **params) -> None:
    from src.repositories import workflow_engine_repo

    with workflow_engine_repo().engine.begin() as conn:
        conn.execute(sa.text(sql), params)


def _approval_rows(root: str) -> list[dict]:
    return _query("SELECT * FROM workflow_approvals WHERE root_run_id = :r ORDER BY created_at, id", r=root)


def _decide(approval: dict, approve: bool, reason: str | None = None) -> None:
    from src.repositories import workflow_approvals_repo

    workflow_approvals_repo().decide(
        approval["id"],
        approve=approve,
        decided_by_user_id=OTHER,
        via="person",
        now=datetime.now(UTC),
        reason=reason,
    )


def _pending(root: str) -> list[dict]:
    return [a for a in _approval_rows(root) if a["state"] == "pending"]


def _invocations(root: str) -> list[dict]:
    return _query("SELECT * FROM workflow_invocations WHERE root_run_id = :r ORDER BY created_at, id", r=root)


def test_a_rejection_returns_the_flow_to_the_start_of_the_block_with_the_reason(svc):
    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    assert not _tick(root, scripted, gate=gate).done
    assert _state(root) == "waiting_for_approval"
    (first,) = _pending(root)
    _decide(first, False, "too long, cut it")

    assert not _tick(root, scripted, gate=gate).done
    assert _state(root) == "waiting_for_approval"
    drafts = [t for t in scripted.tasks if t[0] == "draft"]
    assert [t[1] for t in drafts] == [0, 1]
    assert "too long, cut it" not in drafts[1][2]
    assert "too long, cut it" in scripted.feedback[1] and "too long, cut it" not in scripted.feedback[0]
    states = [(a["state"], a["decision_reason"]) for a in _approval_rows(root)]
    assert states == [("denied", "too long, cut it"), ("pending", None)]
    posts = _step_rows(root, "post")
    assert [(p["iteration"], p["state"]) for p in posts] == [(0, "failed"), (1, "waiting_for_approval")]
    assert posts[0]["decision"]["rejected"] is True and posts[0]["decision"]["rework"]["reason"] == "too long, cut it"
    assert len(_step_rows(root, "draft")) == 2

    _decide(_pending(root)[0], True)
    result = _tick(root, scripted, gate=gate)
    assert result.state == "succeeded"
    assert [name for name, _ in scripted.delivered] == ["post"]


def test_the_block_ends_the_run_rejected_when_it_has_used_its_repeats(svc):
    _, activation = _save(svc, SIMPLE.replace("max_repeats: 2", "max_repeats: 1"))
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "no")
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "still no")
    result = _tick(root, scripted, gate=gate)
    assert result.state == "rejected" and _state(root) == "rejected"
    assert [t[1] for t in scripted.tasks if t[0] == "draft"] == [0, 1]
    assert scripted.delivered == []
    assert "used its 1 repeats" in _query("SELECT error FROM workflow_runs WHERE id = :r", r=root)[0]["error"]
    assert [i["state"] for i in _invocations(root)] == ["cancelled", "cancelled"]


def test_an_expired_approval_does_not_repeat_the_block(svc):
    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _execute(
        "UPDATE workflow_approvals SET expires_at = CURRENT_TIMESTAMP - interval '1 minute' WHERE root_run_id = :r",
        r=root,
    )
    result = _tick(root, scripted, gate=gate)
    assert result.state == "rejected"
    assert [t[1] for t in scripted.tasks if t[0] == "draft"] == [0]
    assert [i["state"] for i in _invocations(root)] == ["cancelled"]


def test_an_approver_that_cannot_answer_ends_the_run_without_a_repeat(svc, monkeypatch):
    from src.repositories import agents_repo

    agents_repo().create(id="ag-reviewer", owner_user_id=OWNER, name="Reviewer", slug="reviewer", status="ready")
    _, activation = _save(svc, ESCALATING)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})

    def broken(action, agent):
        raise RuntimeError("model down")

    gate = A.WorkflowApprovalGate(runner=broken)
    result = _tick(root, scripted, gate=gate)
    assert result.state == "rejected"
    assert [t[1] for t in scripted.tasks if t[0] == "draft"] == [0]
    (row,) = _approval_rows(root)
    assert row["state"] == "denied" and row["decision_code"] == "approver_unavailable"


def test_the_repeat_cleans_up_the_whole_previous_round(svc):
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo

    _, activation = _save(svc, FORKED)
    root = _root(activation)
    scripted = Recording(
        steps={"think": [StepWaiting("agent_run", agent_run_id="r1"), StepWaiting("agent_run", agent_run_id="r1")]},
        outputs={"think": {"ok": True}},
    )
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    pending = _pending(root)
    assert len(pending) == 2
    invocations = {i["invocation_key"].split("#")[0]: i for i in _invocations(root)}
    denied = next(a for a in pending if a["invocation_id"] == invocations["post_a"]["id"])
    voided = next(a for a in pending if a["invocation_id"] == invocations["post_b"]["id"])
    _decide(denied, False, "wrong audience")

    _tick(root, scripted, gate=gate)

    by_id = {a["id"]: a for a in _approval_rows(root)}
    assert by_id[voided["id"]]["state"] == "cancelled"
    assert {i["id"]: i["state"] for i in _invocations(root)}[invocations["post_b"]["id"]] == "cancelled"
    assert scripted.cancelled == ["think"]
    old_think = _step_rows(root, "think")[0]
    assert old_think["state"] == "failed" and old_think["decision"]["retired"] is True
    assert len(_pending(root)) == 2
    assert len(_step_rows(root, "think")) == 2

    _execute("UPDATE workflow_runs SET state = 'running' WHERE id = :r", r=root)
    from src.workflows.errors import RunCancelled

    with pytest.raises(RunCancelled):
        workflow_dispatch_repo().claim_attempt(invocations["post_b"]["id"], worker="late")
    assert (
        workflow_engine_repo().finish_step(root, old_think["id"], "succeeded", None, {"ok": True}, fence=None) is False
    )
    assert _step_rows(root, "think")[0]["state"] == "failed"


def test_an_unsettled_send_of_the_previous_round_holds_the_repeat_back(svc):
    _, activation = _save(svc, FORKED)
    root = _root(activation)
    scripted = Recording(outputs={"think": {"ok": True}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    invocations = {i["invocation_key"].split("#")[0]: i for i in _invocations(root)}
    pending = {a["invocation_id"]: a for a in _pending(root)}
    _decide(pending[invocations["post_a"]["id"]], False, "no")
    _execute("UPDATE workflow_invocations SET state = 'sent' WHERE id = :i", i=invocations["post_b"]["id"])

    waiting = _tick(root, scripted, gate=gate)
    assert not waiting.done
    assert len(_step_rows(root, "post_a")) == 1

    _execute("UPDATE workflow_invocations SET state = 'outcome_unknown' WHERE id = :i", i=invocations["post_b"]["id"])
    held = _tick(root, scripted, gate=gate)
    assert held.state == "outcome_unknown"
    assert len(_step_rows(root, "post_a")) == 1

    _execute("UPDATE workflow_invocations SET state = 'cancelled' WHERE id = :i", i=invocations["post_b"]["id"])
    _tick(root, scripted, gate=gate)
    assert len(_step_rows(root, "post_a")) == 2


def test_a_cancel_that_lands_during_the_cleanup_wins_over_the_next_round(svc, monkeypatch):
    from src.repositories.workflow_engine_pg import WorkflowEnginePgRepository

    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "no")
    original = WorkflowEnginePgRepository.retire_iteration

    def retire_then_cancel(self, root_run_id, run_id, prefix, *, fence):
        found = original(self, root_run_id, run_id, prefix, fence=fence)
        _execute("UPDATE workflow_runs SET cancel_requested_at = CURRENT_TIMESTAMP WHERE id = :r", r=root_run_id)
        return found

    monkeypatch.setattr(WorkflowEnginePgRepository, "retire_iteration", retire_then_cancel)
    result = _tick(root, scripted, gate=gate)
    assert result.state == "cancelled" and _state(root) == "cancelled"
    assert [t[1] for t in scripted.tasks if t[0] == "draft"] == [0]


def test_a_restart_in_the_middle_of_the_cleanup_finishes_it_once(svc, monkeypatch):
    from src.workflows.engine.walk import Walk

    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "no")
    original = Walk.drain_iteration
    crashed: list[int] = []

    def crash(self, name, ctx, iteration):
        if not crashed:
            crashed.append(1)
            raise SimulatedCrash()
        return original(self, name, ctx, iteration)

    monkeypatch.setattr(Walk, "drain_iteration", crash)
    with pytest.raises(SimulatedCrash):
        _tick(root, scripted, gate=gate)
    block = _step_rows(root, "round")[0]
    assert block["decision"]["phase"] == "retiring" and block["decision"]["iteration"] == 0

    assert not _tick(root, scripted, gate=gate).done
    assert [t[1] for t in scripted.tasks if t[0] == "draft"] == [0, 1]
    assert len(_pending(root)) == 1
    after = _step_rows(root, "round")[0]["decision"]
    assert (after["iteration"], after["phase"]) == (1, "running")


def test_an_accepted_write_is_carried_into_the_next_round_and_never_sent_again(svc):
    _, activation = _save(svc, TWO_WRITES)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], True)
    _tick(root, scripted, gate=gate)
    assert [name for name, _ in scripted.delivered] == ["first"]
    _decide(_pending(root)[0], False, "second is wrong")

    _tick(root, scripted, gate=gate)
    firsts = _step_rows(root, "first")
    assert [f["iteration"] for f in firsts] == [0, 1]
    assert firsts[1]["state"] == "succeeded" and firsts[1]["decision"]["carried_forward"] is True
    assert firsts[1]["output"] == firsts[0]["output"]
    assert [name for name, _ in scripted.delivered] == ["first"]
    assert len(_pending(root)) == 1

    _decide(_pending(root)[0], True)
    assert _tick(root, scripted, gate=gate).state == "succeeded"
    assert [name for name, _ in scripted.delivered] == ["first", "second"]


def test_a_later_round_that_would_send_something_else_is_refused(svc):
    _, activation = _save(svc, TWO_WRITES)
    root = _root(activation)
    scripted = Recording(steps={"draft": [StepDone(output={"text": "v1"}), StepDone(output={"text": "v2"})]})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], True)
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "again")
    result = _tick(root, scripted, gate=gate)
    assert result.state == "failed"
    failed = _step_rows(root, "first")[1]
    assert failed["decision"]["code"] == "accepted_write_changed"
    assert [name for name, _ in scripted.delivered] == ["first"]


def test_the_brief_publication_runs_again_in_every_round(svc):
    _, activation = _save(svc, REPEATABLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "rework it")
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], True)
    assert _tick(root, scripted, gate=gate).state == "succeeded"
    assert [name for name, _ in scripted.delivered].count("publish") == 2
    assert [name for name, _ in scripted.delivered].count("post") == 1


def test_a_scripted_denial_repeats_until_the_bound_and_each_round_has_its_own_steps(svc):
    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    denied = ApprovalState("denied", detail={"approval_id": "x", "reason": "no"})
    gate = ScriptedGate(by_iteration={("post", 0): denied, ("post", 1): denied, ("post", 2): denied})
    scripted = Recording(outputs={"draft": {"text": "note"}})
    result = _drive(root, scripted, gate=gate)
    assert result.state == "rejected"
    assert [(r["iteration"], r["state"]) for r in _step_rows(root, "draft")] == [
        (0, "succeeded"),
        (1, "succeeded"),
        (2, "succeeded"),
    ]
    assert len(_step_rows(root, "post")) == 3


def test_a_run_holding_a_block_waits_while_the_switch_is_off(svc, monkeypatch):
    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: False)
    result = _tick(root, scripted, gate=A.WorkflowApprovalGate())
    assert result.state == "blocked" and scripted.tasks == []
    monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: True)
    assert not _tick(root, scripted, gate=A.WorkflowApprovalGate()).done
    assert len(scripted.tasks) == 1


def test_a_test_run_cannot_start_inside_a_block(svc):
    from src.workflows.engine import runs as engine_runs

    saved, _activation = _save(svc, SIMPLE)
    with pytest.raises(engine_runs.RunRefused) as refused:
        engine_runs.start_test_run(
            user={"id": OWNER},
            caller_user_id=OWNER,
            artifact_id=saved["artifact_id"],
            from_step="post",
            seed_run_id="any",
        )
    assert refused.value.code == "step_in_rework"


LATE = (
    HEAD
    + """
do:
  - round:
      rework:
        max_repeats: 2
        do:
          - gather:
              fork:
                later_b:
                  call: slack.post_message
                  input: {channel: $bindings.other, text: "b"}
                  approval: person($bindings.boss)
                write_a:
                  call: slack.post_message
                  input: {channel: $bindings.channel, text: "a"}
                  approval: person($bindings.boss)
"""
)

WITH_AFTER = (
    SIMPLE
    + """
  - after:
      agent: $bindings.writer
      task: "close"
      output_schema: {ok: bool}
"""
)


def _by_step(root: str, name: str) -> list[dict]:
    return [i for i in _invocations(root) if i["invocation_key"].split("#")[0] == name]


def test_a_reconciled_accepted_write_is_recovered_by_the_cleanup_and_never_sent_again(svc):
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo

    _, activation = _save(svc, LATE)
    root = _root(activation)
    scripted = Recording(sends={"write_a": [SendResult("unknown", error="reply lost")]})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    by_invocation = {a["invocation_id"]: a for a in _pending(root)}
    write_a = _by_step(root, "write_a")[0]
    _decide(by_invocation[write_a["id"]], True)
    assert _tick(root, scripted, gate=gate).state == "outcome_unknown"

    receipt = next(i for i in workflow_engine_repo().invocations_for_root(root) if i["id"] == write_a["id"])[
        "receipts"
    ][-1]
    workflow_dispatch_repo().reconcile(receipt["id"], "reconciled_accepted", actor_user_id=OWNER, note=None)
    later = _by_step(root, "later_b")[0]
    _decide(next(a for a in _pending(root) if a["invocation_id"] == later["id"]), False, "wrong audience")

    _tick(root, scripted, gate=gate)

    rows = _step_rows(root, "write_a")
    assert [(r["iteration"], r["state"]) for r in rows] == [(0, "succeeded"), (1, "succeeded")]
    assert rows[0]["decision"]["recovered"] is True and rows[1]["decision"]["carried_forward"] is True
    assert [c for c in scripted.calls if c[0] == "send" and c[1] == "write_a"] == [("send", "write_a", 1)]
    assert len(_by_step(root, "write_a")) == 1


def test_the_cleanup_asks_agents_to_stop_even_while_a_send_of_the_round_is_unsettled(svc):
    _, activation = _save(svc, FORKED)
    root = _root(activation)
    scripted = Recording(
        steps={"think": [StepWaiting("agent_run", agent_run_id="r1")] * 3}, outputs={"think": {"ok": True}}
    )
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    invocations = {i["invocation_key"].split("#")[0]: i for i in _invocations(root)}
    pending = {a["invocation_id"]: a for a in _pending(root)}
    _decide(pending[invocations["post_a"]["id"]], False, "no")
    _execute("UPDATE workflow_invocations SET state = 'sent' WHERE id = :i", i=invocations["post_b"]["id"])
    assert not _tick(root, scripted, gate=gate).done
    assert scripted.cancelled == ["think"]
    assert len(_step_rows(root, "post_a")) == 1


def test_the_next_round_waits_until_the_agent_has_really_stopped(svc):
    _, activation = _save(svc, FORKED)
    root = _root(activation)
    scripted = Recording(
        steps={"think": [StepWaiting("agent_run", agent_run_id="r1")] * 2}, outputs={"think": {"ok": True}}
    )
    scripted.stopped["think"] = False
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    invocations = {i["invocation_key"].split("#")[0]: i for i in _invocations(root)}
    pending = {a["invocation_id"]: a for a in _pending(root)}
    _decide(pending[invocations["post_a"]["id"]], False, "no")
    assert not _tick(root, scripted, gate=gate).done
    assert len(_step_rows(root, "post_a")) == 1
    scripted.stopped["think"] = True
    _tick(root, scripted, gate=gate)
    assert len(_step_rows(root, "post_a")) == 2


def test_a_round_that_is_retiring_refuses_claims_results_and_agent_requests(svc):
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo
    from src.workflows.agent_claims import CLAIM_RETIRING, live_refusal
    from src.workflows.errors import IterationRetired

    _, activation = _save(svc, FORKED)
    root = _root(activation)
    scripted = Recording(steps={"think": [StepWaiting("agent_run", agent_run_id="r1")]})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    invocations = {i["invocation_key"].split("#")[0]: i for i in _invocations(root)}
    pending = {a["invocation_id"]: a for a in _pending(root)}
    _decide(pending[invocations["post_b"]["id"]], True)
    think = _step_rows(root, "think")[0]
    block = _step_rows(root, "round")[0]
    _execute(
        "UPDATE workflow_step_runs SET decision = CAST(:d AS jsonb) WHERE id = :i",
        d='{"iteration": 0, "phase": "retiring"}',
        i=block["id"],
    )
    _execute("UPDATE workflow_runs SET state = 'running' WHERE id = :r", r=root)

    with pytest.raises(IterationRetired):
        workflow_dispatch_repo().claim_attempt(invocations["post_b"]["id"], worker="stale")
    assert workflow_engine_repo().finish_step(root, think["id"], "succeeded", None, {"ok": True}, fence=None) is False
    state = workflow_engine_repo().step_claim_state(root, think["id"])
    assert state["retiring"] is True
    claim = SimpleNamespace(
        run_id=root,
        step_run_id=think["id"],
        authority_epoch=int(state["run_epoch"]),
        attempt=int(state["open_attempt"]),
    )
    assert live_refusal(claim) == CLAIM_RETIRING
    assert workflow_engine_repo().finish_step(
        root, think["id"], "failed", {"retired": True}, None, fence=None, during_retirement=True
    )


def test_a_switch_turned_off_after_the_approval_stops_the_send_and_the_next_round(svc, monkeypatch):
    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})

    class FlipAfterReady(A.WorkflowApprovalGate):
        def evaluate(self, ctx, invocation, plan):
            state = super().evaluate(ctx, invocation, plan)
            if state.status == "ready":
                monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: False)
            return state

    gate = FlipAfterReady()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], True)
    blocked = _tick(root, scripted, gate=gate)
    assert blocked.state == "blocked" and scripted.delivered == []
    monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: True)
    assert _tick(root, scripted, gate=A.WorkflowApprovalGate()).state == "succeeded"
    assert [name for name, _ in scripted.delivered] == ["post"]


def test_a_switch_turned_off_after_a_denial_keeps_the_next_round_from_starting(svc, monkeypatch):
    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "no")

    class FlipAfterDenied(A.WorkflowApprovalGate):
        def evaluate(self, ctx, invocation, plan):
            state = super().evaluate(ctx, invocation, plan)
            if state.status == "denied":
                monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: False)
            return state

    result = _tick(root, scripted, gate=FlipAfterDenied())
    assert result.state == "blocked"
    assert [t[1] for t in scripted.tasks if t[0] == "draft"] == [0]
    monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: True)
    _tick(root, scripted, gate=A.WorkflowApprovalGate())
    assert [t[1] for t in scripted.tasks if t[0] == "draft"] == [0, 1]


def test_a_cancel_between_the_last_check_and_the_advance_does_not_start_the_round(svc, monkeypatch):
    from src.repositories.workflow_engine_pg import WorkflowEnginePgRepository

    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "no")
    original = WorkflowEnginePgRepository.advance_iteration

    def cancel_first(self, root_run_id, control_step_id, decision, *, fence):
        _execute("UPDATE workflow_runs SET cancel_requested_at = CURRENT_TIMESTAMP WHERE id = :r", r=root_run_id)
        return original(self, root_run_id, control_step_id, decision, fence=fence)

    monkeypatch.setattr(WorkflowEnginePgRepository, "advance_iteration", cancel_first)
    result = _tick(root, scripted, gate=gate)
    assert result.state == "cancelled" and _state(root) == "cancelled"
    assert [t[1] for t in scripted.tasks if t[0] == "draft"] == [0]
    assert len(_step_rows(root, "post")) == 1


def test_a_test_run_may_start_after_a_block_that_needed_a_second_round(svc):
    from src.workflows.engine import runs as engine_runs

    saved, activation = _save(svc, WITH_AFTER)
    live = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}, "after": {"ok": True}})
    gate = A.WorkflowApprovalGate()
    _tick(live, scripted, gate=gate)
    _decide(_pending(live)[0], False, "again")
    _tick(live, scripted, gate=gate)
    _decide(_pending(live)[0], True)
    assert _tick(live, scripted, gate=gate).state == "succeeded"

    started = engine_runs.start_test_run(
        user={"id": OWNER},
        caller_user_id=OWNER,
        artifact_id=saved["artifact_id"],
        from_step="after",
        seed_run_id=live,
    )
    result = _drive(started["id"], scripted, gate=ScriptedGate())
    assert result.state == "succeeded"
    seeded = _step_rows(started["id"], "post")
    assert [(r["iteration"], r["state"]) for r in seeded] == [(1, "succeeded")]


def test_readiness_pins_the_approver_agents_digest_and_refuses_one_that_is_not_ready(svc):
    from src.repositories import agents_repo
    from src.workflows import readiness as readiness_module
    from src.workflows.canonical import parse_definition_text
    from src.workflows.rights import agent_digest

    agents_repo().create(id="ag-reviewer", owner_user_id=OWNER, name="Reviewer", slug="reviewer")
    definition = parse_definition_text(ESCALATING)

    draft = readiness_module._Run("art", datetime.now(UTC))
    assert readiness_module._approver_checks(draft, definition, OWNER) == {}
    assert [c.code for c in draft.checks if c.status == "red"] == ["agent_not_ready"]

    _execute("UPDATE agents SET status = 'ready' WHERE id = 'ag-reviewer'")
    ready = readiness_module._Run("art", datetime.now(UTC))
    pins = readiness_module._approver_checks(ready, definition, OWNER)
    assert pins["reviewer"]["agent_id"] == "ag-reviewer"
    assert pins["reviewer"]["digest"] == agent_digest(agents_repo().get_by_id("ag-reviewer"))
    assert not [c for c in ready.checks if c.status == "red"]

    agents_repo().update("ag-reviewer", system_prompt="x" * 5000)
    long_prompt = readiness_module._Run("art", datetime.now(UTC))
    assert readiness_module._approver_checks(long_prompt, definition, OWNER) == {}
    assert [c.code for c in long_prompt.checks if c.status == "red"] == ["approver_unusable"]


STRUCTURED = (
    HEAD
    + """
do:
  - round:
      rework:
        max_repeats: 2
        do:
          - draft:
              agent: $bindings.writer
              task: "Revise this text: $rework.feedback.payload.text"
              input:
                previous_text: $rework.feedback.payload.text
                rejected_step: $rework.feedback.step
              output_schema: {text: string}
          - post:
              call: slack.post_message
              input: {channel: $bindings.channel, text: $draft.output.text}
              approval: person($bindings.boss)
"""
)

SWITCHED = (
    HEAD
    + """
do:
  - round:
      rework:
        max_repeats: 2
        do:
          - draft:
              agent: $bindings.writer
              task: "write"
              output_schema: {text: string}
          - route:
              switch:
                - when: $rework.feedback.reason == "fix"
                  do:
                    - fixed: {agent: $bindings.writer, task: "fix", output_schema: {ok: bool}}
                - default:
                    - plain: {agent: $bindings.writer, task: "plain", output_schema: {ok: bool}}
          - post:
              call: slack.post_message
              input: {channel: $bindings.channel, text: $draft.output.text}
              approval: person($bindings.boss)
  - after:
      agent: $bindings.writer
      task: "close"
      output_schema: {ok: bool}
"""
)


def test_feedback_references_keep_their_shape_in_input_and_go_to_a_placeholder_in_the_task(svc):
    _, activation = _save(svc, STRUCTURED)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note one"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "shorter")
    _tick(root, scripted, gate=gate)
    round_two = next(i for i in scripted.inputs if i[1] == 1)
    assert round_two[2] == {"previous_text": "note one", "rejected_step": "post"}
    task = next(t for t in scripted.tasks if t[1] == 1)[2]
    assert task == "Revise this text: [value 1]"
    assert scripted.feedback[1] == ["note one"]
    first_input = next(i for i in scripted.inputs if i[1] == 0)
    assert first_input[2] == {"previous_text": None, "rejected_step": None}


def test_a_seeded_test_run_after_a_block_restores_the_saved_feedback_and_switch_choices(svc):
    from src.workflows.engine import runs as engine_runs

    saved, activation = _save(svc, SWITCHED)
    live = _root(activation)
    outputs = {"draft": {"text": "note"}, "plain": {"ok": True}, "fixed": {"ok": True}, "after": {"ok": True}}
    scripted = Recording(outputs=outputs)
    gate = A.WorkflowApprovalGate()
    _tick(live, scripted, gate=gate)
    _decide(_pending(live)[0], False, "fix")
    _tick(live, scripted, gate=gate)
    _decide(_pending(live)[0], True)
    assert _tick(live, scripted, gate=gate).state == "succeeded"
    assert [r["iteration"] for r in _step_rows(live, "fixed")] == [1]

    started = engine_runs.start_test_run(
        user={"id": OWNER},
        caller_user_id=OWNER,
        artifact_id=saved["artifact_id"],
        from_step="after",
        seed_run_id=live,
    )
    result = _drive(started["id"], Recording(outputs=outputs), gate=ScriptedGate())
    assert result.state == "succeeded"
    assert [(r["iteration"], r["state"]) for r in _step_rows(started["id"], "fixed")] == [(1, "succeeded")]
    assert _step_rows(started["id"], "plain") == []


def test_a_switch_turned_off_inside_the_claim_transaction_stops_the_send(svc, monkeypatch):
    from src.repositories.workflow_dispatch_pg import WorkflowDispatchPgRepository

    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], True)
    original = WorkflowDispatchPgRepository.claim_attempt

    def flip_then_claim(self, *args, **kwargs):
        monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: False)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(WorkflowDispatchPgRepository, "claim_attempt", flip_then_claim)
    result = _tick(root, scripted, gate=gate)
    assert result.state == "blocked" and scripted.delivered == []
    assert [i["state"] for i in _invocations(root)] == ["planned"]
    monkeypatch.setattr(WorkflowDispatchPgRepository, "claim_attempt", original)
    monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: True)
    assert _tick(root, scripted, gate=gate).state == "succeeded"


def test_a_switch_turned_off_inside_the_advance_does_not_start_the_next_round(svc, monkeypatch):
    from src.repositories.workflow_engine_pg import WorkflowEnginePgRepository

    _, activation = _save(svc, SIMPLE)
    root = _root(activation)
    scripted = Recording(outputs={"draft": {"text": "note"}})
    gate = A.WorkflowApprovalGate()
    _tick(root, scripted, gate=gate)
    _decide(_pending(root)[0], False, "no")
    original = WorkflowEnginePgRepository.advance_iteration

    def flip_then_advance(self, *args, **kwargs):
        monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: False)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(WorkflowEnginePgRepository, "advance_iteration", flip_then_advance)
    result = _tick(root, scripted, gate=gate)
    assert result.state == "blocked"
    assert [t[1] for t in scripted.tasks if t[0] == "draft"] == [0]
    assert _step_rows(root, "round")[0]["decision"]["iteration"] == 0


def test_readiness_ignores_the_approver_agents_state_while_the_switch_is_off(svc, monkeypatch):
    from src.repositories import agents_repo
    from src.workflows import readiness as readiness_module

    agents_repo().create(id="ag-writer", owner_user_id=OWNER, name="Writer", slug="writer")
    agents_repo().create(id="ag-reviewer", owner_user_id=OWNER, name="Reviewer", slug="reviewer")
    plain = (
        HEAD
        + """
do:
  - post:
      call: slack.post_message
      input: {channel: $bindings.channel, text: "x"}
      approval: agent($bindings.reviewer)
"""
    )
    saved, _ = _save(svc, plain)

    def reviewer_reds():
        report = readiness_module.readiness(saved["artifact_id"], probe=False)
        return [c for c in report.checks if c.status == "red" and c.subject == "reviewer"]

    monkeypatch.setattr("src.workflows.readiness.rework_enabled", lambda: False)
    assert reviewer_reds() == []
    monkeypatch.setattr("src.workflows.readiness.rework_enabled", lambda: True)
    assert [c.code for c in reviewer_reds()] == ["agent_not_ready"]


HUMAN_FORK = (
    HEAD
    + """
do:
  - round:
      rework:
        max_repeats: 2
        do:
          - gather:
              fork:
                ask:
                  human: $bindings.boss
                  task: "Is the plan fine?"
                  output_schema: {verdict: [agree, disagree]}
                post_a:
                  call: slack.post_message
                  input: {channel: $bindings.channel, text: "a"}
                  approval: person($bindings.boss)
"""
)


def test_a_pending_human_task_of_a_retired_round_is_cancelled_and_leaves_the_inbox(svc):
    from src.repositories import workflow_human_tasks_repo
    from src.workflows import human_tasks
    from src.workflows.engine.coordinator import Coordinator
    from src.workflows.engine.deterministic import scripted_registry

    _, activation = _save(svc, HUMAN_FORK)
    root = _root(activation)
    scripted = Recording()
    gate = A.WorkflowApprovalGate()

    def tick():
        registry = scripted_registry(scripted, gate)
        registry.register_step("human", human_tasks.HumanStepExecutor())
        return Coordinator(fence=engine_tests._fence(), executors=registry, switch=lambda: True).tick(root)

    tick()
    tasks = workflow_human_tasks_repo()
    now = datetime.now(UTC)
    (first,) = tasks.pending_for_user(OTHER, now)
    assert first["state"] == "open"
    _decide(_pending(root)[0], False, "wrong people")

    tick()

    assert tasks.get(first["id"])["state"] == "cancelled"
    (second,) = tasks.pending_for_user(OTHER, now)
    assert second["id"] != first["id"] and second["state"] == "open"
    old_round = _step_rows(root, "ask")[0]
    assert (old_round["iteration"], old_round["state"]) == (0, "failed")


CONDITIONAL = (
    HEAD
    + """
do:
  - post:
      call: slack.post_message
      input: {channel: $bindings.channel, text: "x"}
      approval: agent($bindings.reviewer) or person($bindings.boss)
"""
)


def test_a_switch_turned_off_inside_the_claim_stops_an_allowed_conditional_approval_outside_a_block(svc, monkeypatch):
    from decimal import Decimal

    from src.repositories import agents_repo
    from src.repositories.workflow_dispatch_pg import WorkflowDispatchPgRepository

    agents_repo().create(id="ag-reviewer", owner_user_id=OWNER, name="Reviewer", slug="reviewer", status="ready")
    _, activation = _save(svc, CONDITIONAL)
    root = _root(activation)
    scripted = Recording()
    monkeypatch.setattr(
        A.WorkflowApprovalGate,
        "_precheck",
        lambda self, ctx, row, action, agent, ai: (None, "model", Decimal(0), "res"),
    )
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(True, "fine"))
    original = WorkflowDispatchPgRepository.claim_attempt

    def flip_then_claim(self, *args, **kwargs):
        monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: False)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(WorkflowDispatchPgRepository, "claim_attempt", flip_then_claim)
    result = _tick(root, scripted, gate=gate)
    assert result.state == "blocked" and scripted.delivered == []
    assert [i["state"] for i in _invocations(root)] == ["planned"]
    assert [a["state"] for a in _approval_rows(root)] == ["approved"]
    monkeypatch.setattr(WorkflowDispatchPgRepository, "claim_attempt", original)
    monkeypatch.setattr("src.workflows.rework.rework_enabled", lambda: True)
    assert _tick(root, scripted, gate=gate).state == "succeeded"
    assert [name for name, _ in scripted.delivered] == ["post"]


def test_a_failed_human_cancellation_keeps_the_retirement_pending_until_the_task_is_closed(svc, monkeypatch):
    from src.repositories import workflow_human_tasks_repo
    from src.workflows import human_tasks
    from src.workflows.engine.coordinator import Coordinator
    from src.workflows.engine.deterministic import scripted_registry

    _, activation = _save(svc, HUMAN_FORK)
    root = _root(activation)
    scripted = Recording()
    gate = A.WorkflowApprovalGate()

    def tick():
        registry = scripted_registry(scripted, gate)
        registry.register_step("human", human_tasks.HumanStepExecutor())
        return Coordinator(fence=engine_tests._fence(), executors=registry, switch=lambda: True).tick(root)

    tick()
    tasks = workflow_human_tasks_repo()
    (first,) = tasks.pending_for_user(OTHER, datetime.now(UTC))
    _decide(_pending(root)[0], False, "wrong people")
    real_cancel = human_tasks.HumanStepExecutor.cancel
    mode = {"value": "raise"}

    def flaky_cancel(self, ctx):
        if mode["value"] == "raise":
            raise RuntimeError("the task store is down")
        if mode["value"] == "ignore":
            return
        real_cancel(self, ctx)

    monkeypatch.setattr(human_tasks.HumanStepExecutor, "cancel", flaky_cancel)
    for failing in ("raise", "ignore"):
        mode["value"] = failing
        assert not tick().done
        assert tasks.get(first["id"])["state"] == "open"
        assert _step_rows(root, "ask")[0]["finished_at"] is None
        assert len(_step_rows(root, "ask")) == 1

    mode["value"] = "work"
    tick()
    assert tasks.get(first["id"])["state"] == "cancelled"
    assert len(_step_rows(root, "ask")) == 2
