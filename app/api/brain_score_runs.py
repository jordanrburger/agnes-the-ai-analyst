from __future__ import annotations

from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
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
from src.brain_score import run_service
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


class BrainScoreBlockedPersonaOut(BaseModel):
    persona_id: str
    label: str
    code: Literal["may_not_view", "agent_narrowed", "persona_inactive"]
    reason: str


class BrainScoreRunPlanOut(BaseModel):
    answers: int
    questions: int
    people: int
    estimate_usd: float
    per_answer_usd: float
    budget_usd: float
    blocked_personas: list[BrainScoreBlockedPersonaOut]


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
