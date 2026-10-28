from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.workflows import require_workflows_enabled
from app.artifacts import access as pub_access
from app.artifacts.access import human_id, require_artifact_level
from app.auth.dependencies import get_current_user, require_person_credential
from src.audit_helpers import log_safe
from src.workflows import reconcile as reconcile_rules
from src.workflows.engine import console
from src.workflows.engine import runs as engine_runs
from src.workflows.engine.runs import RunRefused


def require_artifacts(user: Any = Depends(get_current_user)) -> None:
    pub_access.ensure_artifacts_enabled()


router = APIRouter(tags=["workflows"], dependencies=[Depends(require_artifacts)])

_require_manage = require_artifact_level("manage")


class RunStart(BaseModel):
    idempotency_key: str | None = Field(
        default=None,
        max_length=200,
        description="Send the same key again to get the same run back instead of starting another.",
    )


class TestRunStart(RunStart):
    from_step: str | None = Field(
        default=None, max_length=64, description="Start at this step; earlier steps take their saved outputs."
    )
    seed_run_id: str | None = Field(
        default=None, max_length=100, description="The saved run whose step outputs seed the test run."
    )
    replay_run_id: str | None = Field(
        default=None,
        max_length=100,
        description="An earlier run of this workflow: the test run takes its input and event context. "
        "Not combined with from_step or seed_run_id.",
    )
    expected_activation_id: str | None = Field(
        default=None,
        max_length=100,
        description="With replay_run_id: refuse with version_changed if the active activation is another one.",
    )


class RunOut(BaseModel):
    id: str
    artifact_id: str
    activation_id: str
    mode: str
    state: str
    trigger_kind: str
    owner_user_id: str
    initiator_user_id: str | None = None
    seeded_from_run_id: str | None = None
    parent_run_id: str | None = None
    replayed_from_run_id: str | None = None
    replay_context: dict[str, Any] | None = None
    error: str | None = None
    cancel_requested_at: datetime | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created: bool | None = None


class RunBudgetOut(BaseModel):
    accounted_usd: str
    settled_usd: str
    reserved_usd: str
    includes_reserved: bool


class RunConsoleOut(RunOut):
    initiator_name: str | None = None
    budget: RunBudgetOut | None = None


class RunNextScheduleOut(BaseModel):
    status: Literal["scheduled", "due", "paused", "inactive", "previous_open"]
    next_at: datetime | None = None


class RunListConsoleOut(BaseModel):
    data: list[RunConsoleOut]
    next_schedule: RunNextScheduleOut | None = None


class ActivityOut(BaseModel):
    at: datetime
    kind: str
    run_id: str
    step_path: str | None = None
    branch: str | None = None
    state: str | None = None
    attempts: int | None = None


class ProgressOut(BaseModel):
    finished: int
    counts: dict[str, int]
    current: list[str]


class RunConsoleDetailOut(BaseModel):
    initiator_name: str | None = None
    progress: ProgressOut
    activity: list[ActivityOut]
    activity_truncated: bool = False
    budget: RunBudgetOut
    definition_version: int | None = None
    definition: dict[str, Any] | None = None


class RunDetailOut(BaseModel):
    run: RunOut
    runs: list[dict[str, Any]]
    steps: list[dict[str, Any]]
    invocations: list[dict[str, Any]]
    paths: dict[str, Any]
    reduced: bool = Field(
        default=False,
        description="True when you may only settle actions of unknown outcome: nothing else of the run is shown.",
    )


class RunDetailConsoleOut(RunDetailOut):
    console: RunConsoleDetailOut | None = None


class ReconcileBody(BaseModel):
    outcome: Literal["accepted", "not_sent"] = Field(
        description="accepted: the outside service did take it. not_sent: nothing was sent."
    )
    note: str | None = Field(default=None, max_length=500, description="What you checked, kept with the receipt.")


class ReconcileOut(BaseModel):
    run_id: str
    invocation_id: str
    state: str
    receipt_state: str
    already_decided: bool


class CancelOut(BaseModel):
    run_id: str
    state: str
    already_finished: bool


def _refused(exc: RunRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message})


@router.post("/api/workflows/{artifact_id}/runs", status_code=201, response_model=RunOut)
def start_run(
    body: RunStart | None = None,
    ctx: Any = Depends(_require_manage),
    _enabled: None = Depends(require_workflows_enabled),
) -> dict:
    """Start a run of the workflow's active version with its owner's authority. Only the owner may."""
    user, pub, _level = ctx
    pub_access.require_person(user)
    try:
        run = engine_runs.start_run(
            caller_user_id=human_id(user),
            artifact_id=pub["id"],
            idempotency_key=(body.idempotency_key if body else None),
        )
    except RunRefused as exc:
        raise _refused(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="workflow.run.start",
        resource=run["id"],
        params={"artifact_id": pub["id"], "created": run["created"]},
    )
    return run


@router.post("/api/workflows/{artifact_id}/test-runs", status_code=201, response_model=RunOut)
def start_test_run(
    body: TestRunStart | None = None,
    ctx: Any = Depends(_require_manage),
    _enabled: None = Depends(require_workflows_enabled),
) -> dict:
    """Start a test run: reads run live, writes are simulated. With from_step and seed_run_id it starts at that step; with replay_run_id it runs the active version over that run's input."""
    user, pub, _level = ctx
    pub_access.require_person(user)
    request = body or TestRunStart()
    try:
        run = engine_runs.start_test_run(
            user=user,
            caller_user_id=human_id(user),
            artifact_id=pub["id"],
            from_step=request.from_step,
            seed_run_id=request.seed_run_id,
            idempotency_key=request.idempotency_key,
            replay_run_id=request.replay_run_id,
            expected_activation_id=request.expected_activation_id,
        )
    except RunRefused as exc:
        raise _refused(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="workflow.run.test",
        resource=run["id"],
        params={
            "artifact_id": pub["id"],
            "from_step": request.from_step,
            "seed_run_id": request.seed_run_id,
            "replay_run_id": request.replay_run_id,
            "created": run["created"],
        },
    )
    return run


@router.get("/api/workflows/{artifact_id}/runs", response_model=RunListConsoleOut)
def list_runs(
    limit: int = Query(default=50, ge=1, le=200),
    before: str | None = Query(default=None, max_length=100, description="A run id: only runs older than it."),
    ctx: Any = Depends(_require_manage),
) -> dict:
    """The workflow's runs, newest first. An Editor sees them; stays available when workflows are turned off."""
    _user, pub, _level = ctx
    return {
        "data": engine_runs.list_runs(artifact_id=pub["id"], limit=limit, before=before),
        "next_schedule": console.next_schedule(pub["id"]),
    }


@router.get("/api/workflow-runs/{run_id}", response_model=RunDetailConsoleOut)
def show_run(run_id: str, user: Any = Depends(get_current_user)) -> dict:
    """One run: its steps, nested runs, every attempt and receipt, and which paths it exercised."""
    try:
        return engine_runs.inspect_run(user=user, caller_user_id=human_id(user), run_id=run_id)
    except RunRefused as exc:
        raise _refused(exc) from exc


@router.post("/api/workflow-runs/{run_id}/cancel", response_model=CancelOut)
def cancel_run(run_id: str, user: Any = Depends(get_current_user)) -> dict:
    """Stop a run and every run nested in it. An attempt in flight becomes outcome-unknown and is never retried."""
    try:
        result = engine_runs.cancel_run(user=user, caller_user_id=human_id(user), run_id=run_id)
    except RunRefused as exc:
        raise _refused(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="workflow.run.cancel",
        resource=result["run_id"],
        params={"already_finished": result["already_finished"]},
    )
    return result


@router.post("/api/workflow-runs/{run_id}/invocations/{invocation_id}/reconcile", response_model=ReconcileOut)
def reconcile_invocation(
    run_id: str, invocation_id: str, body: ReconcileBody, user: Any = Depends(require_person_credential)
) -> dict:
    """Say whether an action whose outcome is unknown was sent. The owner, an active deputy or the person whose connection made the send. The run then carries on; sending the same answer again is harmless."""
    person = human_id(user)
    try:
        result = reconcile_rules.reconcile_invocation(
            user_id=person, run_id=run_id, invocation_id=invocation_id, outcome=body.outcome, note=body.note
        )
    except reconcile_rules.ReconcileRefused as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message}) from exc
    log_safe(
        user_id=person,
        action="workflow.invocation.reconcile",
        resource=invocation_id,
        params={
            "run_id": run_id,
            "root_run_id": result["root_run_id"],
            "outcome": body.outcome,
            "already_decided": result["already_decided"],
        },
    )
    return {k: result[k] for k in ReconcileOut.model_fields}


__all__ = ["router"]
