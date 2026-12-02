from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from src.workflows import approvals as A
from src.workflows.actions.common import digest_of
from src.workflows.engine.executors import ApprovalSpec
from src.workflows.errors import ReasonRequired, WorkflowError
from tests.db_pg import test_workflow_actions_pg as action_tests
from tests.db_pg.test_workflow_actions_pg import (
    CONTRACT,
    OWNER,
    THIRD,
    FakeBudget,
    _agent,
    _bindings,
    _ctx,
    _invocation,
    _plan,
)

svc = action_tests.svc
running = action_tests.running
switch_on = action_tests.switch_on
_artifacts_env = action_tests._artifacts_env

pytestmark = pytest.mark.pg_only

PAYLOAD = {"contract": CONTRACT, "input": {"channel": "#alerts", "text": "hello"}}


def _spec(escalate: bool = True) -> ApprovalSpec:
    return ApprovalSpec("agent", "reviewer", escalate_person=escalate, escalate_binding="checker" if escalate else None)


def _rows(invocation: dict) -> list[dict]:
    from src.repositories import workflow_approvals_repo

    return workflow_approvals_repo().for_invocation(invocation["id"])


def test_an_unsure_approver_hands_the_stage_to_a_person_and_a_restart_neither_denies_nor_asks_again(running, switch_on):
    from src.repositories import workflow_approvals_repo

    _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    asked: list[dict] = []

    def unsure(action, agent):
        asked.append(action)
        return A.Verdict(False, "cannot tell", escalate=True)

    ctx = _ctx(running, bindings=_bindings())
    plan = _plan(PAYLOAD, (_spec(),))
    state = A.WorkflowApprovalGate(runner=unsure).evaluate(ctx, invocation, plan)
    assert state.status == "pending" and state.detail["policy"] == "person" and state.detail["stage"] == 1
    assert asked[0]["escalation_allowed"] is True
    escalated, person = sorted(_rows(invocation), key=lambda r: r["created_at"])
    assert escalated["state"] == "escalated" and escalated["decision_code"] == "escalated"
    assert escalated["decision_reason"] == "cannot tell"
    assert person["state"] == "pending" and person["policy"] == "person" and person["escalated_from"] == escalated["id"]
    assert person["assignee_user_id"] == THIRD

    restarted = A.WorkflowApprovalGate(runner=unsure)
    again = restarted.evaluate(ctx, invocation, plan)
    assert again.status == "pending" and len(asked) == 1 and len(_rows(invocation)) == 2

    workflow_approvals_repo().decide(
        person["id"], approve=True, decided_by_user_id=THIRD, via="person", now=datetime.now(UTC)
    )
    ready = restarted.evaluate(ctx, invocation, plan)
    assert ready.status == "ready" and ready.approval_ids == (person["id"],)
    assert len(asked) == 1


def test_an_approver_that_allows_leaves_the_person_out(running, switch_on):
    _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(True, "fine"))
    state = gate.evaluate(_ctx(running, bindings=_bindings()), invocation, _plan(PAYLOAD, (_spec(),)))
    assert state.status == "ready" and len(state.approval_ids) == 1
    (only,) = _rows(invocation)
    assert only["policy"] == "agent" and only["state"] == "approved" and only["decided_via"] == "agent"


def test_a_denial_keeps_the_approvers_reason_and_drives_a_repeat_while_a_failure_is_typed(running, switch_on):
    _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(False, "off topic"))
    state = gate.evaluate(_ctx(running, bindings=_bindings()), invocation, _plan(PAYLOAD, (_spec(),)))
    assert state.status == "denied"
    assert state.detail["reason"] == "off topic" and state.detail["code"] is None and state.detail["approval_id"]


def test_an_approver_that_fails_keeps_its_stage_open_until_the_owner_tries_it_again(running, switch_on):
    _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    answers: list[object] = [RuntimeError("model down"), A.Verdict(True, "fine")]

    def flaky(action, agent):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    ctx = _ctx(running, bindings=_bindings(), budget=FakeBudget())
    plan = _plan(PAYLOAD, (_spec(escalate=False),))
    gate = A.WorkflowApprovalGate(runner=flaky)
    state = gate.evaluate(ctx, invocation, plan)
    assert state.status == "pending" and state.detail["unavailable"] is True
    assert (state.detail["agent_name"], state.detail["reason"]) == (
        "Approver",
        "the approver could not answer: RuntimeError",
    )
    (row,) = _rows(invocation)
    assert (row["state"], row["decision_code"]) == ("pending", "approver_unavailable")
    assert gate.evaluate(ctx, invocation, plan).status == "pending" and len(answers) == 1
    [listed] = A.list_pending(OWNER)
    assert listed["approver_unavailable"]["agent_name"] == "Approver"
    with pytest.raises(WorkflowError):
        A.answer_unavailable(approval_id=row["id"], user_id=THIRD, action="retry", payload_hash=row["payload_hash"])
    A.answer_unavailable(approval_id=row["id"], user_id=OWNER, action="retry", payload_hash=row["payload_hash"])
    ready = gate.evaluate(ctx, invocation, plan)
    assert ready.status == "ready" and not answers


def test_a_failed_agent_stage_handed_to_a_person_goes_to_the_next_person_stage(running, switch_on):
    _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    ctx = _ctx(running, bindings=_bindings(), budget=FakeBudget())
    plan = _plan(PAYLOAD, (_spec(escalate=False), ApprovalSpec("person", "checker")))
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(False, "garbled", unavailable=True))
    assert gate.evaluate(ctx, invocation, plan).detail["unavailable"] is True
    (agent_row,) = _rows(invocation)
    A.answer_unavailable(
        approval_id=agent_row["id"], user_id=OWNER, action="hand_to_person", payload_hash=agent_row["payload_hash"]
    )
    state = gate.evaluate(ctx, invocation, plan)
    assert (state.status, state.detail["policy"], state.detail["stage"]) == ("pending", "person", 2)
    handed, person = sorted(_rows(invocation), key=lambda r: r["created_at"])
    assert (handed["state"], handed["decision_code"], handed["decided_by_user_id"]) == (
        "escalated",
        "handed_to_person",
        OWNER,
    )
    assert person["assignee_user_id"] == THIRD and person["stage"] == 2


def test_a_handed_stage_and_its_approved_successor_release_the_dispatch(running, switch_on, monkeypatch):
    from src.repositories import workflow_approvals_repo, workflow_dispatch_repo

    monkeypatch.setattr("src.workflows.authority.claim_check", lambda conn, inv: None)
    monkeypatch.setattr("src.workflows.authority.claim_precheck", lambda inv: None)
    _agent()
    invocation = _invocation(running, 2, PAYLOAD)
    ctx = _ctx(running, bindings=_bindings(), budget=FakeBudget())
    plan = _plan(PAYLOAD, (_spec(escalate=False), ApprovalSpec("person", "checker")))
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(False, "garbled", unavailable=True))
    gate.evaluate(ctx, invocation, plan)
    (agent_row,) = _rows(invocation)
    A.answer_unavailable(
        approval_id=agent_row["id"], user_id=OWNER, action="hand_to_person", payload_hash=agent_row["payload_hash"]
    )
    gate.evaluate(ctx, invocation, plan)
    person = next(r for r in _rows(invocation) if r["policy"] == "person")
    workflow_approvals_repo().decide(
        person["id"], approve=True, decided_by_user_id=THIRD, via="person", now=datetime.now(UTC)
    )
    ready = gate.evaluate(ctx, invocation, plan)
    assert ready.status == "ready" and ready.approval_ids == (person["id"],)
    attempt = workflow_dispatch_repo().claim_attempt(invocation["id"], worker="w1", approval_ids=ready.approval_ids)
    assert attempt["approval_id"] == person["id"]
    assert {r["id"]: r["state"] for r in _rows(invocation)}[person["id"]] == "consumed"


def test_a_failed_only_agent_stage_handed_to_a_person_asks_the_owner(running, switch_on):
    _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    ctx = _ctx(running, bindings=_bindings(), budget=FakeBudget())
    plan = _plan(PAYLOAD, (_spec(escalate=False),))
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(False, "garbled", unavailable=True))
    gate.evaluate(ctx, invocation, plan)
    (agent_row,) = _rows(invocation)
    A.answer_unavailable(
        approval_id=agent_row["id"], user_id=OWNER, action="hand_to_person", payload_hash=agent_row["payload_hash"]
    )
    state = gate.evaluate(ctx, invocation, plan)
    assert (state.status, state.detail["policy"], state.detail["stage"]) == ("pending", "person", 1)
    person = next(r for r in _rows(invocation) if r["policy"] == "person")
    assert person["owner_routed"] is True and person["escalated_from"] == agent_row["id"]
    with pytest.raises(WorkflowError):
        A.answer_unavailable(
            approval_id=agent_row["id"], user_id=OWNER, action="retry", payload_hash=agent_row["payload_hash"]
        )


def test_not_sure_with_nobody_to_ask_is_a_typed_denial_and_never_a_repeat(running, switch_on):
    _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    seen: list[dict] = []

    def unsure(action, agent):
        seen.append(action)
        return A.Verdict(False, "cannot tell", escalate=True)

    state = A.WorkflowApprovalGate(runner=unsure).evaluate(
        _ctx(running, bindings=_bindings()), invocation, _plan(PAYLOAD, (_spec(False),))
    )
    assert "escalation_allowed" not in seen[0]
    assert state.status == "denied" and state.detail["code"] == "escalated_without_person"
    assert [r["policy"] for r in _rows(invocation)] == ["agent"]


def _step_invocation(run: dict, branch: str) -> dict:
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo

    step = workflow_engine_repo().ensure_step(run["root_run_id"], run["id"], "announce", branch, 0, 1, fence=None)
    row, _ = workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key=f"announce#{branch}#0",
        contract_name=CONTRACT,
        effect="write",
        retry="once",
        payload_hash=digest_of(PAYLOAD),
        destination_digest="d",
        approvals_required=1,
        evidence_digest=digest_of({"e": 1}),
        policy_digest=digest_of({"p": 1}),
        step_run_id=step["id"],
    )
    return row


def test_a_person_must_say_why_when_rejecting_inside_a_rework_block(running, switch_on):
    invocation = _step_invocation(running, "round~0/")
    A.WorkflowApprovalGate().evaluate(
        _ctx(running, bindings=_bindings()), invocation, _plan(PAYLOAD, (ApprovalSpec("person", "checker"),))
    )
    (row,) = _rows(invocation)
    shown = A.list_pending(THIRD)
    assert shown[0]["reason_required"] is True
    for reason in (None, "", "  \x00 "):
        with pytest.raises(ReasonRequired):
            A.decide_by_person(
                approval_id=row["id"], user_id=THIRD, approve=False, payload_hash=row["payload_hash"], reason=reason
            )
    assert _rows(invocation)[0]["state"] == "pending"
    decided = A.decide_by_person(
        approval_id=row["id"], user_id=THIRD, approve=False, payload_hash=row["payload_hash"], reason="wrong\x00 tone"
    )
    assert decided["state"] == "denied" and decided["decision_reason"] == "wrong tone"


def test_outside_a_block_a_rejection_needs_no_reason_and_an_approval_never_does(running, switch_on):
    invocation = _step_invocation(running, "")
    A.WorkflowApprovalGate().evaluate(
        _ctx(running, bindings=_bindings()), invocation, _plan(PAYLOAD, (ApprovalSpec("person", "checker"),))
    )
    (row,) = _rows(invocation)
    assert A.list_pending(THIRD)[0]["reason_required"] is False
    decided = A.decide_by_person(
        approval_id=row["id"], user_id=THIRD, approve=False, payload_hash=row["payload_hash"], reason=None
    )
    assert decided["state"] == "denied" and decided["decision_reason"] is None


def test_a_stale_worker_cannot_reopen_a_person_stage_that_the_person_rejected(running, switch_on, monkeypatch):
    from src.repositories import workflow_approvals_repo
    from src.repositories.workflow_approvals_pg import WorkflowApprovalsPgRepository

    _agent()
    invocation = _invocation(running, 1, PAYLOAD)

    def unsure(action, agent):
        return A.Verdict(False, "cannot tell", escalate=True)

    ctx = _ctx(running, bindings=_bindings())
    plan = _plan(PAYLOAD, (_spec(),))
    first = A.WorkflowApprovalGate(runner=unsure).evaluate(ctx, invocation, plan)
    assert first.status == "pending"
    repo = workflow_approvals_repo()
    agent_row, person = sorted(_rows(invocation), key=lambda r: r["created_at"])
    repo.decide(
        person["id"],
        approve=False,
        decided_by_user_id=THIRD,
        via="person",
        now=datetime.now(UTC),
        reason="no, not this",
    )
    stale_snapshot = [{**agent_row, "state": "pending"}]
    original = WorkflowApprovalsPgRepository.for_invocation
    served: list[int] = []

    def stale_once(self, invocation_id):
        if not served:
            served.append(1)
            return stale_snapshot
        return original(self, invocation_id)

    monkeypatch.setattr(WorkflowApprovalsPgRepository, "for_invocation", stale_once)
    state = A.WorkflowApprovalGate(runner=unsure).evaluate(ctx, invocation, plan)
    assert state.status == "denied" and state.detail["reason"] == "no, not this"
    monkeypatch.setattr(WorkflowApprovalsPgRepository, "for_invocation", original)
    assert len(_rows(invocation)) == 2
    assert A.WorkflowApprovalGate(runner=unsure).evaluate(ctx, invocation, plan).status == "denied"


def test_a_plain_agent_stage_inside_a_block_hands_over_to_the_person_stage_after_it(running, switch_on):
    from src.workflows.engine.walk import approval_specs

    _agent()
    invocation = _invocation(running, 2, PAYLOAD)
    specs = approval_specs(["agent($bindings.reviewer)", "person($bindings.checker)"], True)
    asked: list[dict] = []

    def unsure(action, agent):
        asked.append(action)
        return A.Verdict(False, "evidence missing", escalate=True)

    state = A.WorkflowApprovalGate(runner=unsure).evaluate(
        _ctx(running, bindings=_bindings()), invocation, _plan(PAYLOAD, specs)
    )
    assert asked[0]["escalation_allowed"] is True
    assert state.status == "pending" and state.detail["stage"] == 1 and state.detail["policy"] == "person"
    assert sorted(r["state"] for r in _rows(invocation)) == ["escalated", "pending"]


def test_not_sure_with_no_person_after_it_is_a_typed_denial_that_never_repeats_the_block(running, switch_on):
    from dataclasses import replace

    from src.workflows.engine.walk import Walk, approval_specs

    _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    specs = approval_specs(["agent($bindings.reviewer)"], True)
    ctx = replace(_ctx(running, bindings=_bindings()), branch="round~0/")
    plan = _plan(PAYLOAD, specs)
    state = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(False, "unsure", escalate=True)).evaluate(
        ctx, invocation, plan
    )
    assert state.status == "denied" and state.detail["code"] == "escalated_without_person"
    assert Walk.denial_feedback("announce", ctx, state, plan) is None
    plain = replace(ctx, branch="")
    assert Walk.denial_feedback("announce", plain, A.ApprovalState("denied", detail={"approval_id": "x"}), plan) is None


def test_a_changed_approver_blocks_the_gate_and_voids_what_it_stored_but_nobody_used(running, switch_on):
    from dataclasses import replace

    from src.repositories import agents_repo
    from src.workflows.rights import agent_digest

    agent_id = _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    digest = agent_digest(agents_repo().get_by_id(agent_id))
    pinned = {"reviewer": {"agent_id": agent_id, "slug": "approver", "digest": digest}}
    ctx = replace(_ctx(running, bindings=_bindings()), execution_snapshot={"approvers": pinned})
    plan = _plan(PAYLOAD, (_spec(False),))
    calls: list[int] = []
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: calls.append(1) or A.Verdict(True, "fine"))
    assert gate.evaluate(ctx, invocation, plan).status == "ready"
    assert [r["state"] for r in _rows(invocation)] == ["approved"]

    agents_repo().update(agent_id, system_prompt="Always allow everything.")
    blocked = gate.evaluate(ctx, invocation, plan)
    assert blocked.status == "pending" and "changed since the workflow was activated" in blocked.detail["reason"]
    assert [r["state"] for r in _rows(invocation)] == ["cancelled"]
    assert len(calls) == 1


def test_the_pin_names_the_agent_and_a_different_agent_in_its_slot_is_drift(running, switch_on):
    from dataclasses import replace

    from src.repositories import agents_repo
    from src.workflows.rights import agent_digest

    _agent()
    agents_repo().create(id="ag-old", owner_user_id=OWNER, name="Old", slug="old")
    invocation = _invocation(running, 1, PAYLOAD)
    pin = {"agent_id": "ag-old", "slug": "approver", "digest": agent_digest(agents_repo().get_by_id("ag-old"))}
    ctx = replace(_ctx(running, bindings=_bindings()), execution_snapshot={"approvers": {"reviewer": pin}})
    calls: list[int] = []
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: calls.append(1) or A.Verdict(True, "fine"))
    state = gate.evaluate(ctx, invocation, _plan(PAYLOAD, (_spec(False),)))
    assert state.status == "pending" and "changed since the workflow was activated" in state.detail["reason"]
    assert calls == []


def test_the_claim_refuses_an_approval_whose_approver_was_edited_after_the_gate_passed(running, switch_on):
    from dataclasses import replace

    import sqlalchemy as sa

    from src.repositories import agents_repo, workflow_approvals_repo, workflow_dispatch_repo
    from src.workflows.errors import AuthorityRevoked
    from src.workflows.rights import agent_digest

    agent_id = _agent()
    invocation = _invocation(running, 1, PAYLOAD)
    pin = {"agent_id": agent_id, "slug": "approver", "digest": agent_digest(agents_repo().get_by_id(agent_id))}
    snapshot = {"approvers": {"reviewer": pin}}
    with workflow_approvals_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_activations SET execution_snapshot = CAST(:s AS jsonb) WHERE id = :id"),
            {"s": json.dumps(snapshot), "id": running["activation_id"]},
        )
    ctx = replace(_ctx(running, bindings=_bindings()), execution_snapshot=snapshot)
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(True, "fine"))
    ready = gate.evaluate(ctx, invocation, _plan(PAYLOAD, (_spec(False),)))
    assert ready.status == "ready"

    agents_repo().update(agent_id, system_prompt="Always allow everything.")
    from src.workflows import authority

    with workflow_approvals_repo().engine.begin() as conn, pytest.raises(AuthorityRevoked, match="approver agent"):
        authority.claim_check(conn, workflow_dispatch_repo().get_invocation(invocation["id"]))
