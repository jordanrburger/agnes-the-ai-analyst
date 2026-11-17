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


class ApprovalClosed(WorkflowError):
    code = "approval_closed"


class ReasonRequired(WorkflowError):
    code = "reason_required"


class TaskClosed(WorkflowError):
    code = "task_closed"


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
