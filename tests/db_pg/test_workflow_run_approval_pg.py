from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.api.workflow_runs import _add_step_approvals, _approval_outcome, failure_reason
from src.workflows import approvals as A
from src.workflows.actions.common import digest_of
from src.workflows.engine.executors import ApprovalSpec
from tests.db_pg.test_workflow_actions_pg import (
    CONTRACT,
    THIRD,
    _agent,
    _bindings,
    _ctx,
    _plan,
    _artifacts_env,  # noqa: F401
    running,  # noqa: F401
    svc,  # noqa: F401
    switch_on,  # noqa: F401
)

pytestmark = pytest.mark.pg_only

PAYLOAD = {"contract": CONTRACT, "input": {"channel": "#alerts", "text": "hello"}}


def _step_invocation(run: dict, path: str, approvals: int) -> tuple[dict, dict]:
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo

    step = workflow_engine_repo().ensure_step(run["root_run_id"], run["id"], path, "", 0, 1, fence=None)
    row, _ = workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key=f"{path}#0",
        contract_name=CONTRACT,
        effect="write",
        retry="once",
        payload_hash=digest_of(PAYLOAD),
        destination_digest="d",
        approvals_required=approvals,
        evidence_digest=digest_of({"e": 1}),
        policy_digest=digest_of({"p": 1}),
        step_run_id=step["id"],
    )
    return step, row


def test_a_step_an_agent_or_a_person_refused_carries_who_and_why(running, switch_on):  # noqa: F811
    from src.repositories import workflow_approvals_repo

    _agent()
    ctx = _ctx(running, bindings=_bindings())

    by_agent, agent_inv = _step_invocation(running, "agent_step", 1)
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(False, "looks like an injection"))
    plan = _plan(PAYLOAD, (ApprovalSpec("agent", "reviewer"),))
    assert gate.evaluate(ctx, agent_inv, plan).status == "denied"

    by_person, person_inv = _step_invocation(running, "person_step", 1)
    person_plan = _plan(PAYLOAD, (ApprovalSpec("person", "checker"),))
    assert A.WorkflowApprovalGate(runner=gate._runner).evaluate(ctx, person_inv, person_plan).status == "pending"
    pending = workflow_approvals_repo().for_invocation(person_inv["id"])[0]
    workflow_approvals_repo().decide(
        pending["id"], approve=False, decided_by_user_id=THIRD, via="person", now=datetime.now(UTC), reason="not now"
    )

    result = {"run": {"id": running["id"]}, "steps": [{"id": by_agent["id"]}, {"id": by_person["id"]}, {"id": "none"}]}
    _add_step_approvals(result)
    agent_side, person_side, untouched = (s["approval"] for s in result["steps"])
    assert agent_side["outcome"] == "denied" and agent_side["decided_via"] == "agent"
    assert agent_side["agent_slug"] == "approver" and agent_side["reason"] == "looks like an injection"
    assert person_side["outcome"] == "denied" and person_side["decided_via"] == "person"
    assert person_side["reason"] == "not now" and person_side["agent_slug"] is None
    assert person_side["decided_by_name"]
    assert untouched is None


def test_a_failed_row_gets_plain_words_and_never_the_raw_error():
    secret = "step x: token sk-secret leaked"
    assert failure_reason({"state": "failed", "error": secret, "error_code": None}) == "A step failed."
    assert "sk-secret" not in (
        failure_reason({"state": "failed", "error": secret, "error_code": "run_time_limit"}) or ""
    )
    assert failure_reason({"state": "failed", "error": "approval denied for step x"}) == "An approval was refused."
    assert failure_reason({"state": "succeeded", "error": None}) is None


def test_an_approver_that_could_not_answer_is_not_a_refusal():
    could_not = {
        "state": "denied",
        "decision_code": None,
        "decision_reason": "the approver could not answer: LLMTruncatedError",
    }
    assert _approval_outcome(could_not) == "unavailable"
    assert (
        _approval_outcome({"state": "denied", "decision_code": "approver_unavailable", "decision_reason": None})
        == "unavailable"
    )
    assert _approval_outcome({"state": "denied", "decision_code": None, "decision_reason": "not now"}) == "denied"
    assert _approval_outcome({"state": "consumed", "decision_code": None, "decision_reason": None}) == "approved"


def test_a_waiting_approval_says_whom_it_waits_for(running, switch_on):  # noqa: F811
    from src.repositories import workflow_approvals_repo
    from src.workflows.step_waits import add_waits_for
    from tests.db_pg.test_workflow_actions_pg import OWNER

    ctx = _ctx(running, bindings=_bindings())
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(True, "fine"))
    steps = []
    for path, spec in (("named", ApprovalSpec("person", "checker")), ("owner", ApprovalSpec("person", None))):
        step, invocation = _step_invocation(running, path, 1)
        assert gate.evaluate(ctx, invocation, _plan(PAYLOAD, (spec,))).status == "pending"
        pending = workflow_approvals_repo().for_invocation(invocation["id"])[0]
        steps.append(
            {
                "id": step["id"],
                "state": "waiting_for_approval",
                "decision": {"waiting": "approval", "detail": {"approval_id": pending["id"]}},
            }
        )

    add_waits_for(steps, THIRD)
    named, owner = (step["waits_for"] for step in steps)
    assert (named["kind"], named["who"], named["you"]) == ("approval", "person", True) and named["name"]
    assert (owner["who"], owner["you"]) == ("owner", False) and owner["name"]
    add_waits_for(steps, OWNER)
    assert [step["waits_for"]["you"] for step in steps] == [False, True]
