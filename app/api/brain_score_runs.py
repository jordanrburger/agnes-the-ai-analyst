from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.brain_score import (
    ID_MAX,
    BrainScoreRunOut,
    PersonaId,
    _require_brain_score,
    _require_postgres,
    _served,
)
from app.auth.access import require_admin
from app.auth.dependencies import require_human_credential
from src.audit_helpers import log_safe
from src.brain_score import review, run_service
from src.brain_score.service import MAX_PERSONAS

router = APIRouter(
    prefix="/api/admin/brain-score",
    tags=["brain-score"],
    dependencies=[Depends(require_admin), Depends(_require_brain_score), Depends(_require_postgres)],
)


class RunStartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False
    budget_usd: float | None = Field(None, gt=0, le=10000)
    idempotency_key: str | None = Field(None, max_length=200)
    persona_ids: list[PersonaId] | None = Field(None, max_length=MAX_PERSONAS)
    story_mode: Literal["live", "record"] | None = None


class BrainScoreBlockedPersonaOut(BaseModel):
    persona_id: str
    label: str
    code: Literal["may_not_view", "agent_narrowed", "persona_inactive"]
    reason: str


class BrainScoreStoryPlanOut(BaseModel):
    chats: int
    estimate_usd: float
    mode: Literal["live", "record", "replay"]


class BrainScoreRunPlanOut(BaseModel):
    answers: int
    questions: int
    people: int
    estimate_usd: float
    per_answer_usd: float
    budget_usd: float
    blocked_personas: list[BrainScoreBlockedPersonaOut]
    story: BrainScoreStoryPlanOut | None = None


class BrainScoreRunStartedOut(BaseModel):
    run_id: str
    job_id: str
    deduped: bool


class BrainScoreRunListOut(BaseModel):
    data: list[BrainScoreRunOut]
    has_more: bool
    next_cursor: str | None


class BrainScoreRunCancelOut(BaseModel):
    run_id: str
    status: str
    cancelled: bool


class BrainScoreBreakdownOut(BaseModel):
    score: int | None
    complete: bool
    coverage: list[int]
    right: list[int]
    trusted: list[int]
    access: list[int]
    leaks: int
    median_steps: float | None
    cost_usd: float
    cost_per_answer_usd: float | None
    comparable_to: str | None
    change: int | None
    regressions: list[list[str]]
    fixes: list[list[str]]


class BrainScoreGridCellOut(BaseModel):
    question_id: str
    persona_id: str
    attempt_id: str | None
    grade: str | None
    path: str | None
    leak: bool
    change: Literal["worse", "better"] | None
    status: Literal["waiting", "running", "done", "error", "skipped"]


class BrainScoreRunQuestionOut(BaseModel):
    id: str
    question: str
    removed: bool


class BrainScoreRunPersonaOut(BaseModel):
    id: str
    label: str | None
    removed: bool


class BrainScoreStoryStepResultOut(BaseModel):
    position: int
    kind: Literal["chat", "brain"]
    outcome: dict[str, Any]
    checks: list[dict[str, Any]]


class BrainScoreStoryResultOut(BaseModel):
    mode: Literal["live", "record", "replay"]
    recording_mismatches: int = 0
    checks_ok: int
    checks_total: int
    not_checked: int
    first_failed_step: str | None = None
    steps: list[BrainScoreStoryStepResultOut]


class BrainScoreRunDetailOut(BaseModel):
    run: BrainScoreRunOut
    breakdown: BrainScoreBreakdownOut | None
    grid: list[BrainScoreGridCellOut]
    questions: list[BrainScoreRunQuestionOut]
    personas: list[BrainScoreRunPersonaOut]
    story: BrainScoreStoryResultOut | None = None


class BrainScoreDiagnosisOut(BaseModel):
    gap_kind: str
    explanation: str
    suggested_fix: str
    confidence: str
    target: Literal["brain", "set"] = "brain"


class BrainScoreAttemptOut(BaseModel):
    id: str
    run_id: str
    question_id: str
    persona_id: str
    repeat_index: int
    status: str
    answer_grade: str | None
    original_answer_grade: str | None
    path_grade: str | None
    points: float | None
    leak: bool
    steps: int | None
    cost_usd: float | None
    drift_state: Literal["open", "confirmed", "rejected"] | None
    drift_decided_by: str | None
    drift_decided_at: datetime | None
    expectation_version: int | None
    review_proposal_id: str | None
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    content_hidden: bool | None = None
    expected_text: str | None = None
    answer: str | None = None
    leaked: list[str] | None = None
    transcript: list[dict[str, Any]] | None = None
    tools: list[dict[str, Any]] | None = None
    drift: dict[str, Any] | None = None
    diagnosis: BrainScoreDiagnosisOut | None = None
    error_message: str | None = None


class BrainScoreDriftDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["confirm", "reject"]
    expectation_version: int = Field(ge=1)


class BrainScoreDriftDecisionOut(BaseModel):
    attempt_id: str
    drift_state: Literal["open", "confirmed", "rejected"]
    answer_grade: str | None


class BrainScoreReviewOut(BaseModel):
    proposal_id: str
    proposal_url: str


class BrainScoreCompareChangeOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    question_id: str
    persona_id: str
    from_grade: str = Field(alias="from")
    to_grade: str = Field(alias="to")
    from_answer: str | None = None
    to_answer: str | None = None
    content_hidden: bool | None = None


class BrainScoreCompareOut(BaseModel):
    comparable: bool
    run: BrainScoreRunOut
    against: BrainScoreRunOut | None
    changes: list[BrainScoreCompareChangeOut]


@router.post(
    "/sets/{set_id}/runs",
    response_model=BrainScoreRunPlanOut | BrainScoreRunStartedOut,
    responses={202: {"model": BrainScoreRunStartedOut}},
)
def start_run(
    set_id: str,
    body: RunStartBody,
    request: Request,
    response: Response,
    admin: dict = Depends(require_admin),
    _human: dict = Depends(require_human_credential),
):
    """Price a run of a set, or with `confirm: true` start it as a paid background run.

    Without `confirm` it answers 200 with the answers it would ask, the estimate and the personas left out.
    With `confirm` it answers 202 `{run_id, job_id, deduped}`; the same `idempotency_key` returns the same run.
    The run stops at `budget_usd` even when the estimate is higher. `422 nothing_to_run` when no persona remains,
    `409 run_in_progress` (with `run_id`) while another run of the set is queued or running.
    """
    payload = getattr(request.state, "token_payload", None) or {}
    token_kind = str(payload.get("typ") or "session")
    budget = Decimal(str(body.budget_usd)) if body.budget_usd is not None else None
    status, out = _served(
        lambda: run_service.start_run(
            set_id,
            user=admin,
            token_kind=token_kind,
            confirm=body.confirm,
            budget_usd=budget,
            idempotency_key=body.idempotency_key,
            persona_ids=body.persona_ids,
            story_mode=body.story_mode,
        )
    )
    response.status_code = status
    return out


@router.get("/sets/{set_id}/runs", response_model=BrainScoreRunListOut)
def list_runs(
    set_id: str,
    limit: int = Query(20, ge=1, le=run_service.RUNS_LIMIT_MAX),
    cursor: str | None = Query(None, max_length=ID_MAX),
    admin: dict = Depends(require_admin),
):
    """The set's runs, newest first, as `{data, has_more, next_cursor}`."""
    return _served(lambda: run_service.list_runs(set_id, limit=limit, cursor=cursor), where="query")


@router.post("/runs/{run_id}/cancel", response_model=BrainScoreRunCancelOut)
def cancel_run(run_id: str, admin: dict = Depends(require_admin)):
    """Cancel a queued or running run; a run that already ended answers `cancelled: false` with its status."""
    return _served(lambda: run_service.cancel_run(run_id, user=admin))


@router.get("/runs/{run_id}", response_model=BrainScoreRunDetailOut)
def get_run(run_id: str, admin: dict = Depends(require_admin)):
    """One run with its breakdown and a grid cell per question and persona.

    A cell's `grade` and `path` stay null until one of its answers is graded; `change` compares the pair's points
    with the previous finished run when that run asked the same plan. `questions` and `personas` list every question
    and persona the run asked, with `removed` set for those no longer in the set, and the question as the run asked
    it. The grid carries no answer content. Only a read of a run that has ended is audited, so following a running
    one leaves no trail.
    """
    out = _served(lambda: run_service.run_detail(run_id))
    if out["run"]["status"] not in run_service.ACTIVE_STATUSES:
        log_safe(
            user_id=admin["id"],
            action="brain_score.run.read",
            resource=f"brain_score_run:{run_id}",
            params={"run_id": run_id, "status": out["run"]["status"]},
            result="success",
        )
    return out


@router.get("/attempts/{attempt_id}", response_model=BrainScoreAttemptOut, response_model_exclude_unset=True)
def get_attempt(attempt_id: str, admin: dict = Depends(require_admin)):
    """One answer of a run: its grades, cost and drift state, and its content when the caller may view as the persona.

    Content is the expected answer at the version the answer was graded against, the answer, the leaked figures,
    the transcript (at most 200 messages, null once chat retention removed it), the tool summary, the changed
    figure and the diagnosis. Without the view-as right those fields are left out and `content_hidden` is true.
    """
    return _served(lambda: run_service.attempt_view(attempt_id, user=admin))


@router.post("/attempts/{attempt_id}/drift", response_model=BrainScoreDriftDecisionOut)
def decide_drift(
    attempt_id: str,
    body: BrainScoreDriftDecisionIn,
    admin: dict = Depends(require_admin),
    _human: dict = Depends(require_human_credential),
):
    """Confirm or reject a changed figure.

    Reject grades the answer wrong. Confirm grades it right and writes the new figure into that persona's expected
    answer, checked against `expectation_version`. `404 no_drift`, `409 drift_already_decided`, `403 content_hidden`
    without the view-as right, `409 stale_expectation` when the expected answer changed since, and
    `409 cannot_rewrite_expected` when the old figure is not in it exactly once; the last two leave the drift open.
    Needs a person's own credential.
    """
    return _served(
        lambda: run_service.decide_drift(
            attempt_id, user=admin, action=body.action, expectation_version=body.expectation_version
        )
    )


@router.post("/attempts/{attempt_id}/review", response_model=BrainScoreReviewOut)
def send_to_review(
    attempt_id: str,
    admin: dict = Depends(require_admin),
    _human: dict = Depends(require_human_credential),
):
    """Send a miss's diagnosis to Brain review as an improvement proposal, without the answer's figures.

    The proposal waits in Brain's Needs review queue for an admin: its scope is held for the admin to choose who gets
    it, it carries the person who answered as a suggested scope, applied on approval only when the approving admin may view as them, it is decided by admins only, and it points at the attempt through a reviewer evidence row. `proposal_url` is
    the page that shows it. A second call returns the same proposal. `404 no_diagnosis`, `403 content_hidden`
    without the view-as right, `409 diagnosis_targets_set` when the diagnosis says the Brain Score set itself needs
    the fix, `409 review_in_progress` while another call is sending it. Needs a person's own credential.
    """
    proposal_id = _served(lambda: review.send_to_review(attempt_id, user=admin))
    return {"proposal_id": proposal_id, "proposal_url": review.proposal_url(proposal_id)}


@router.get("/compare", response_model=BrainScoreCompareOut, response_model_exclude_unset=True)
def compare_runs(
    run: str = Query(..., min_length=1, max_length=ID_MAX),
    against: str | None = Query(None, min_length=1, max_length=ID_MAX),
    admin: dict = Depends(require_admin),
):
    """The questions and personas whose grade changed between two runs.

    `against` defaults to the previous finished run of the set. Two runs compare only when both finished with a
    score on the same plan; otherwise `comparable` is false and `changes` is empty. The answers on each side are
    left out, with `content_hidden`, when the caller may not view as that persona.
    """
    return _served(lambda: run_service.compare_runs(run, against, user=admin), where="query")


def _delete_test_data(run_id: str, admin: dict) -> None:
    from datetime import UTC

    from src.brain_score.service import BrainScoreRefusal
    from src.brain_testing.cleanup import TestDataNotFound, delete_run_data

    try:
        delete_run_data(run_id, deleted_by=str(admin.get("id") or ""), now=datetime.now(UTC))
    except TestDataNotFound:
        raise BrainScoreRefusal(404, "test_data_not_found", "This run wrote no hidden test data.") from None


@router.delete("/runs/{run_id}/test-data", status_code=204, response_class=Response)
def delete_run_test_data(run_id: str = Path(max_length=ID_MAX), admin: dict = Depends(require_admin)):
    """Delete the hidden test data a run's story wrote, at once rather than after its 7 days.

    Deleting data that is already gone answers 204 as well. 404 `test_data_not_found` when the run wrote none.
    """
    _served(lambda: _delete_test_data(run_id, admin))
    return Response(status_code=204)
