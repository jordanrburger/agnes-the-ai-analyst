from __future__ import annotations

import uuid


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


class WorkflowError(Exception):
    code = "workflow_error"

    def __init__(self, message: str = ""):
        super().__init__(message or self.code)
        self.message = message or self.code


class PayloadConflict(WorkflowError):
    code = "payload_conflict"


class EpochMismatch(WorkflowError):
    code = "epoch_mismatch"


class WorkflowPaused(WorkflowError):
    code = "workflow_paused"


class ActivationConflict(WorkflowError):
    code = "activation_conflict"


class ActivationInactive(WorkflowError):
    code = "activation_inactive"


class ActivationReplaced(ActivationInactive):
    code = "activation_replaced"


class RunCancelled(WorkflowError):
    code = "run_cancelled"


class DryRunWrite(WorkflowError):
    code = "dry_run_write"


class AlreadyInFlight(WorkflowError):
    code = "already_in_flight"


class AlreadyCompleted(WorkflowError):
    code = "already_completed"


class OutcomeUnknown(WorkflowError):
    code = "outcome_unknown"


class AttemptsExhausted(WorkflowError):
    code = "attempts_exhausted"


class ApprovalNotValid(WorkflowError):
    code = "approval_not_valid"


class NotEligible(WorkflowError):
    code = "not_eligible"


class OwnerFixed(WorkflowError):
    code = "instance_workflow_owner_fixed"


class OwnerNotPerson(WorkflowError):
    code = "workflow_owner_not_person"


class ApprovalClosed(WorkflowError):
    code = "approval_closed"


class ReasonRequired(WorkflowError):
    code = "reason_required"


class StepNotStored(WorkflowError):
    code = "step_not_stored"


class TaskClosed(WorkflowError):
    code = "task_closed"


class IdempotencyConflict(WorkflowError):
    code = "idempotency_key_reused"


class InvalidAnswer(WorkflowError):
    code = "invalid_answer"


class ConsentExists(WorkflowError):
    code = "consent_exists"


class NestingTooDeep(WorkflowError):
    code = "nesting_too_deep"


class SeedNotAllowed(WorkflowError):
    code = "seed_not_allowed"


class ReplayRefused(WorkflowError):
    code = "replay_not_allowed"

    def __init__(self, code: str, message: str, status: int = 403):
        super().__init__(message)
        self.code = code
        self.status = status


class RerunRefused(WorkflowError):
    code = "rerun_not_allowed"

    def __init__(self, code: str, message: str, status: int = 409, run_id: str | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.run_id = run_id


class AuthorityRevoked(WorkflowError):
    code = "authority_revoked"


SWITCH_OFF_ERROR = "workflows are switched off"
FEATURE_DISABLED = "feature_disabled"
WORKFLOW_PAUSED = "workflow_paused"
NOT_AUTHORIZED = "not_authorized"
RUN_TIME_LIMIT = "run_time_limit"
AUTHORITY_UNAVAILABLE = "authority_unavailable"
NOT_SENT = "not_sent"
BLOCKED_TOO_LONG = "blocked_too_long"
ACTIVATION_REPLACED = "activation_replaced"
ACTIVATION_REPLACED_REASON = "another version was activated, or the workflow was deactivated, while this run was open"
TICKS_LOST = "ticks_lost"
NESTED_VERSION_MOVED = "nested_version_moved"


class IterationRetired(WorkflowError):
    code = "iteration_retired"


class FormChanged(WorkflowError):
    code = "form_changed"


class FormNotAvailable(WorkflowError):
    code = "form_not_found"


class FormIdempotencyConflict(WorkflowError):
    code = "idempotency_conflict"


class FormLimited(WorkflowError):
    def __init__(self, code: str, message: str, retry_after: int):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


PAUSED_BECAUSE: dict[str, str] = {
    "consent_revoked": (
        "This workflow is paused because someone withdrew a consent it relies on. Ask them to lend it again, or "
        "change the workflow so it no longer needs it, then resume the workflow and activate it again"
    ),
    "ownership_transfer": (
        "This workflow is paused because it was handed to a new owner. The new owner checks it, then resumes it "
        "and activates it again"
    ),
    "owner_left": (
        "This workflow is paused because its owner left. An admin hands it to someone else, who resumes it and "
        "activates it again"
    ),
    "trashed": "This workflow is paused because it was moved to the bin. Restore it, then resume it",
    "failure_threshold": (
        "This workflow is paused because its runs kept failing, or one failed for a reason that will not go away "
        "on its own. Fix the cause, then resume it"
    ),
    "owner_request": "This workflow is paused. Resume it to start runs again",
}
NEEDS_REACTIVATION = (
    "A consent, a deputy or the owner of this workflow changed since it was activated. Activate it again before it runs"
)


def paused_message(reason: str | None) -> str:
    return PAUSED_BECAUSE.get(str(reason or ""), PAUSED_BECAUSE["owner_request"])


def output_fields_message(name: str) -> str:
    return f"Agent step {name!r} needs output fields: say what it answers with."
