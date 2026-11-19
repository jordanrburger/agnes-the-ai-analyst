from __future__ import annotations

import logging
from typing import Any, Literal

from src.workflows import operators, rights
from src.workflows.engine.coordinator import TERMINAL_STATES
from src.workflows.errors import NotEligible, WorkflowError

logger = logging.getLogger(__name__)

OUTCOMES = {"accepted": "reconciled_accepted", "not_sent": "reconciled_not_sent"}
MAX_NOTE_CHARS = 500
OPERATION = "resolve_outcome_unknown"

Role = Literal["owner", "deputy", "instance_admin", "lender"]


class ReconcileRefused(WorkflowError):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.status = status


def role_for(user_id: str, artifact_id: str, invocation: dict[str, Any], principal: Any = None) -> Role | None:
    try:
        operator = operators.resolve_operator(user_id, artifact_id, OPERATION, principal=principal)
    except NotEligible:
        operator = None
    except WorkflowError:
        return None
    if operator is not None:
        return operator.role
    if invocation.get("consent_id") and invocation.get("credential_subject_user_id") == user_id:
        return "lender"
    return None


def can_reconcile(user_id: str, artifact_id: str, invocation: dict[str, Any], principal: Any = None) -> bool:
    return (
        invocation.get("state") == "outcome_unknown"
        and role_for(user_id, artifact_id, invocation, principal) is not None
    )


def _refusal_for(user_id: str, run: dict[str, Any]) -> ReconcileRefused:
    visible = rights.artifact_rights(user_id, run["artifact_id"], "manage").ok or (
        run.get("initiator_user_id") is not None and run["initiator_user_id"] == user_id
    )
    if visible:
        return ReconcileRefused(
            "not_allowed",
            "only the workflow's owner, an active deputy, or the person whose connection made the send can settle it",
            403,
        )
    return ReconcileRefused("invocation_not_found", "no such action in this run", 404)


def _already(dispatch: Any, invocation_id: str, target: str, root_run_id: str, run_id: str) -> dict[str, Any]:
    receipt = dispatch.latest_receipt(invocation_id)
    invocation = dispatch.get_invocation(invocation_id)
    if receipt is not None and receipt["state"] == target:
        return _answer(run_id, root_run_id, invocation, receipt, already=True)
    if receipt is not None and receipt["state"] in OUTCOMES.values():
        raise ReconcileRefused("already_decided_differently", "someone else already settled this action the other way")
    raise ReconcileRefused("not_unknown", "this action is not waiting for a person to settle it")


def _answer(
    run_id: str, root_run_id: str, invocation: dict[str, Any], receipt: dict[str, Any], *, already: bool
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "root_run_id": root_run_id,
        "invocation_id": invocation["id"],
        "state": invocation["state"],
        "receipt_state": receipt["state"],
        "already_decided": already,
    }


def reconcile_invocation(
    *, user_id: str, run_id: str, invocation_id: str, outcome: str, note: str | None, principal: Any = None
) -> dict[str, Any]:
    from src.repositories import artifacts_repo, workflow_authority_repo, workflow_dispatch_repo, workflow_runs_repo

    target = OUTCOMES.get(outcome)
    if target is None:
        raise ReconcileRefused("invalid_outcome", "the outcome is accepted or not_sent", 422)
    if note is not None and len(note) > MAX_NOTE_CHARS:
        raise ReconcileRefused("note_too_long", f"the note is at most {MAX_NOTE_CHARS} characters", 422)
    dispatch = workflow_dispatch_repo()
    run = workflow_runs_repo().get(run_id)
    invocation = dispatch.get_invocation(invocation_id)
    if run is None or invocation is None or invocation["root_run_id"] != run["root_run_id"]:
        raise ReconcileRefused("invocation_not_found", "no such action in this run", 404)
    if invocation["run_id"] != run_id:
        run = workflow_runs_repo().get(invocation["run_id"]) or run
        run_id = run["id"]
    artifact_id = run["artifact_id"]
    if artifacts_repo().get(artifact_id) is None:
        raise ReconcileRefused("invocation_not_found", "no such action in this run", 404)
    role = role_for(user_id, artifact_id, invocation, principal)
    if role is None:
        raise _refusal_for(user_id, run)
    root_run_id = run["root_run_id"]
    authority = workflow_authority_repo()
    events: list[str] = []

    def check_and_record(conn: Any, settled: dict[str, Any]) -> None:
        if role != "lender":
            authority.actor_role_in(conn, artifact_id, user_id, instance_admin=role == "instance_admin")
        if role == "deputy":
            events.append(
                authority.record_deputy_event_in(
                    conn,
                    artifact_id=artifact_id,
                    deputy_user_id=user_id,
                    action=OPERATION,
                    run_id=run_id,
                    detail={"invocation_id": invocation_id, "outcome": outcome},
                )
            )

    receipt_id = dispatch.unknown_receipt_id(invocation_id)
    settled = None
    if receipt_id is not None:
        try:
            settled = dispatch.reconcile(
                receipt_id,
                target,
                actor_user_id=user_id,
                note=note,
                in_txn=check_and_record,
                terminal=outcome == "not_sent",
            )
        except NotEligible as exc:
            raise ReconcileRefused("not_allowed", exc.message, 403) from exc
    if settled is None:
        answer = _already(dispatch, invocation_id, target, root_run_id, run_id)
    else:
        answer = _answer(
            run_id, root_run_id, dispatch.get_invocation(invocation_id) or invocation, settled, already=False
        )
    root = workflow_runs_repo().get(root_run_id)
    if root is not None and root["state"] not in TERMINAL_STATES:
        _wake(root_run_id)
    if events:
        _tell_owner(user_id, artifact_id, events[0], outcome)
    return answer


def _wake(root_run_id: str) -> None:
    from src.workflows.engine import jobs

    try:
        jobs.kick_run(root_run_id)
    except Exception:
        logger.warning("workflow run %s could not be woken after a reconciliation", root_run_id, exc_info=True)


def _tell_owner(user_id: str, artifact_id: str, event_id: str, outcome: str) -> None:
    from src.repositories import workflows_repo

    try:
        workflow = workflows_repo().get(artifact_id) or {}
        operators.notify_deputy_action(
            operators.Operator(user_id, artifact_id, workflow.get("owner_user_id") or "", "deputy"),
            event_id,
            "settled an action as sent" if outcome == "accepted" else "settled an action as not sent",
        )
    except Exception:
        logger.warning("the owner was not told about deputy event %s", event_id, exc_info=True)
