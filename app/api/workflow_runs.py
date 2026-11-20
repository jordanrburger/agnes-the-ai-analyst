from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.exc import OperationalError

from app.api.workflow_approvals import FieldOriginOut
from app.api.workflows import hide_instance_workflow_unless_admin, require_workflows_surface
from app.api.workflows_authority import WorkflowCheckOut, _viewer
from app.artifacts import access as pub_access
from app.artifacts.access import human_id, require_artifact_level
from app.auth.dependencies import get_current_user, require_person_credential
from src.audit_helpers import log_safe
from src.workflows import reconcile as reconcile_rules
from src.workflows.engine import console
from src.workflows.engine import rerun as engine_rerun
from src.workflows.engine import runs as engine_runs
from src.workflows.engine.runs import RunRefused


def require_artifacts(user: Any = Depends(get_current_user)) -> None:
    pub_access.ensure_artifacts_enabled()


router = APIRouter(tags=["workflows"], dependencies=[Depends(require_artifacts)])

_require_manage = require_artifact_level("manage")


def _manage_or_deputy(request: Request, artifact_id: str = Path(), user: Any = Depends(get_current_user)):
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.repositories import artifacts_repo

    try:
        return _require_manage(request, artifact_id, user)
    except HTTPException:
        if isinstance(user, PRINCIPAL_TYPES) or not engine_runs.deputy_of(artifact_id, human_id(user)):
            raise
    artifact = artifacts_repo().get(artifact_id)
    return user, artifact, pub_access.effective_level(user, artifact)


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
    input: dict[str, Any] | None = Field(
        default=None,
        description="For a workflow that starts from a form: the answers a submission would carry. Not allowed with seed_run_id or replay_run_id.",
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
    version: int | None = Field(
        default=None,
        ge=1,
        description="A saved version to test instead of the active one. Its readiness check must show no problem "
        "except the data-sharing acknowledgements. Not combined with from_step, seed_run_id or replay_run_id.",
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
    rerun_of_run_id: str | None = Field(
        default=None, description="For a run started with Run again from the failed step: the failed run it continues."
    )
    error: str | None = None
    cancel_requested_at: datetime | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created: bool | None = None
    started_from: Literal["jira"] | None = Field(
        default=None, description="For a run a webhook started: jira when a new Jira issue started it."
    )

    @model_validator(mode="before")
    @classmethod
    def _started_from(cls, data: Any) -> Any:
        from collections.abc import Mapping

        from src.workflows import jira_events

        if isinstance(data, Mapping) and jira_events.started_by_jira(data.get("trigger_kind"), data.get("trigger_key")):
            return {**data, "started_from": "jira"}
        return data


class RunCostOut(BaseModel):
    usd: str = Field(description="What the run has cost so far: the settled cost of its steps and nested runs.")
    final: bool = Field(
        description="False while a step is still running or its cost is not known yet; the amount can still grow."
    )


class RunConsoleOut(RunOut):
    initiator_name: str | None = None
    definition_version: int | None = Field(
        default=None, description="The saved version of the workflow this run's activation ran."
    )
    cost: RunCostOut | None = None


class RunNextScheduleOut(BaseModel):
    status: Literal["scheduled", "due", "paused", "inactive", "previous_open"]
    next_at: datetime | None = None


class RunListConsoleOut(BaseModel):
    data: list[RunConsoleOut]
    next_schedule: RunNextScheduleOut | None = None


class RunsSummaryOut(BaseModel):
    runs: int
    steps_executed: int
    total_usd: str
    average_usd: str | None = None
    cost_final: bool
    has_runs: bool
    since: datetime
    until: datetime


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


class RerunProblemOut(BaseModel):
    code: str
    message: str


class RerunStateOut(BaseModel):
    run_id: str | None = Field(default=None, description="The run that already ran this one again, if any.")
    allowed: bool = Field(description="Whether you may run it again: the workflow's owner or an active deputy.")
    problem: RerunProblemOut | None = Field(
        default=None, description="Why it cannot be run again now; null when it can (or already was)."
    )
    takes_over: list[str] = Field(
        default_factory=list,
        description="Ids of this run's steps that succeeded: a rerun takes their outputs and does not run or "
        "approve them again.",
    )


class RunConsoleDetailOut(BaseModel):
    initiator_name: str | None = None
    progress: ProgressOut
    activity: list[ActivityOut]
    activity_truncated: bool = False
    cost: RunCostOut
    definition_version: int | None = None
    definition: dict[str, Any] | None = None
    blocked_checks: list[WorkflowCheckOut] = Field(
        default_factory=list,
        description="While the run is blocked: the readiness checks that are red now, with what to do about each.",
    )
    field_origins: dict[str, list[FieldOriginOut]] = Field(
        default_factory=dict,
        description="Per call step of this run's own pinned definition: where the workflow takes each input from.",
    )
    version_test: bool = Field(
        default=False, description="True for a test run of a saved version that was not active when it started."
    )
    disclosure_not_acknowledged: list[str] = Field(
        default_factory=list,
        description="For a test run of a version that was not active: the data-sharing sentences an activation "
        "would ask the owner to acknowledge. Nothing was acknowledged; the run only simulated those writes.",
    )
    rerun: RerunStateOut | None = Field(
        default=None, description="For a failed live run: whether it can be run again from its failed step."
    )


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


class RerunStepOut(BaseModel):
    step_path: str
    branch: str
    iteration: int


class RerunOut(RunOut):
    takes_over: list[RerunStepOut] = Field(
        default_factory=list,
        description="The steps of the failed run that succeeded: the new run takes their outputs and does not run "
        "or approve them again.",
    )


def _refused(exc: RunRefused) -> HTTPException:
    detail = {"error": exc.code, "message": exc.message}
    if exc.run_id is not None:
        detail["run_id"] = exc.run_id
    return HTTPException(status_code=exc.status, detail=detail)


@router.post("/api/workflows/{artifact_id}/runs", status_code=201, response_model=RunOut)
def start_run(
    body: RunStart | None = None,
    ctx: Any = Depends(_require_manage),
    _enabled: None = Depends(require_workflows_surface),
) -> dict:
    """Start a run of the workflow's active version with its owner's authority. Only the owner may."""
    user, pub, _level = ctx
    pub_access.require_person(user)
    try:
        run = engine_runs.start_run(
            caller_user_id=human_id(user),
            artifact_id=pub["id"],
            idempotency_key=(body.idempotency_key if body else None),
            principal=user,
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
    _enabled: None = Depends(require_workflows_surface),
) -> dict:
    """Start a test run: reads run live, writes are simulated. With from_step and seed_run_id it starts at that step; with replay_run_id it runs the active version over that run's input; with version it tests that saved version. A test reads with the owner's access, so an Editor tests only a version the owner saved or one that was activated (`403 owner_must_test` otherwise)."""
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
            input_value=request.input,
            replay_run_id=request.replay_run_id,
            expected_activation_id=request.expected_activation_id,
            version_number=request.version,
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
            "version": request.version,
            "created": run["created"],
        },
    )
    return run


RunStatusGroup = Literal["running", "needs_you", "failed", "stopped", "finished"]
RunModeFilter = Literal["live", "test"]


class RunFilter:
    def __init__(
        self,
        since: datetime | None = Query(
            default=None, description="Timezone-aware instant: only runs created at or after it."
        ),
        until: datetime | None = Query(
            default=None, description="Timezone-aware instant: only runs created before it. Default: now."
        ),
        status: list[RunStatusGroup] | None = Query(
            default=None,
            description="Repeatable. running (queued, running, stopping), needs_you, failed, stopped, finished.",
        ),
        mode: RunModeFilter | None = Query(default=None, description="live or test; omitted: both."),
    ):
        self.since = since
        self.until = until
        self.status_groups = tuple(dict.fromkeys(status)) if status else None
        self.mode = mode

    def resolve(self, *, default_window: bool) -> tuple[datetime | None, datetime | None]:
        for value in (self.since, self.until):
            if value is not None and value.tzinfo is None:
                raise _bad_filter("since and until need a timezone, for example 2026-10-01T00:00:00Z.")
        since = self.since.astimezone(UTC) if self.since else None
        until = self.until.astimezone(UTC) if self.until else None
        if until is None and (since is not None or default_window):
            until = datetime.now(UTC)
        if since is None and until is not None and default_window:
            since = until - console.SUMMARY_WINDOW_DEFAULT
        if since is not None and until is not None:
            if since >= until:
                raise _bad_filter("since must be before until.")
            if until - since > console.SUMMARY_WINDOW_MAX:
                raise _bad_filter("The date range can be at most 366 days.")
        return since, until


def _bad_filter(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail={"error": "invalid_filter", "message": message})


class RunsSummaryTimeoutDetail(BaseModel):
    error: Literal["summary_timeout"]
    message: str


class RunsSummaryTimeoutOut(BaseModel):
    detail: RunsSummaryTimeoutDetail


_INVALID_FILTER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "InvalidFilterOut",
    "required": ["detail"],
    "properties": {
        "detail": {
            "type": "object",
            "required": ["error", "message"],
            "properties": {"error": {"type": "string", "const": "invalid_filter"}, "message": {"type": "string"}},
        }
    },
}

_FILTER_ERRORS: dict[int | str, dict[str, Any]] = {
    422: {
        "description": (
            "Validation error. An unknown status or mode answers FastAPI's validation list; a naive, reversed or "
            "too long date range answers `{detail: {error: invalid_filter, message}}`."
        ),
        "content": {
            "application/json": {
                "schema": {
                    "anyOf": [
                        {"$ref": "#/components/schemas/HTTPValidationError"},
                        _INVALID_FILTER_SCHEMA,
                    ]
                }
            },
        },
    },
}


@router.get("/api/workflows/{artifact_id}/runs", response_model=RunListConsoleOut, responses=_FILTER_ERRORS)
def list_runs(
    artifact_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    before: str | None = Query(
        default=None,
        max_length=100,
        description="A run id: only runs older than it. An id that is not this workflow's returns no runs.",
    ),
    definition_version: int | None = Query(
        default=None, ge=1, le=2147483647, description="Only runs whose activation ran this saved version."
    ),
    flt: RunFilter = Depends(),
    ctx: Any = Depends(_manage_or_deputy),
) -> dict:
    """The workflow's runs, newest first, optionally filtered by date, status group, mode and saved version. An Editor or an active deputy sees them; stays available when workflows are turned off."""
    from app.instance_config import get_agent_workflows_works

    user, pub, _level = ctx
    hide_instance_workflow_unless_admin(user, pub["id"])
    since, until = flt.resolve(default_window=False)
    versioned = get_agent_workflows_works()
    rows = engine_runs.list_runs(
        artifact_id=pub["id"],
        limit=limit,
        before=before,
        since=since,
        until=until,
        status_groups=flt.status_groups,
        mode=flt.mode,
        definition_version=definition_version if versioned else None,
    )
    return {
        "data": rows if versioned else [row | {"definition_version": None} for row in rows],
        "next_schedule": console.next_schedule(pub["id"]),
    }


@router.get(
    "/api/workflows/{artifact_id}/runs/summary",
    response_model=RunsSummaryOut,
    responses={
        **_FILTER_ERRORS,
        503: {
            "model": RunsSummaryTimeoutOut,
            "description": "The period is too large to add up in time: `{detail: {error: summary_timeout, message}}`.",
        },
    },
)
def runs_summary(
    artifact_id: str,
    flt: RunFilter = Depends(),
    ctx: Any = Depends(_manage_or_deputy),
    _enabled: None = Depends(require_workflows_surface),
) -> dict:
    """Runs, steps executed and cost of the runs created in a period (default: the last 30 days). Cost is each run's lifetime cost, reserved amounts included."""
    _user, pub, _level = ctx
    since, until = flt.resolve(default_window=True)
    assert since is not None and until is not None
    try:
        return console.runs_summary(pub["id"], since=since, until=until, status_groups=flt.status_groups, mode=flt.mode)
    except OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) != "57014":
            raise
        raise HTTPException(
            status_code=503,
            detail={"error": "summary_timeout", "message": "The summary took too long. Narrow the date range."},
        ) from exc


@router.get("/api/workflow-runs/{run_id}", response_model=RunDetailConsoleOut)
def show_run(run_id: str, user: Any = Depends(get_current_user)) -> dict:
    """One run: its steps, nested runs, every attempt and receipt, and which paths it exercised. An Editor, the person who started it or an active deputy may open it; a deputy who cannot read the workflow gets no definition."""
    try:
        result = engine_runs.inspect_run(user=user, caller_user_id=human_id(user), run_id=run_id)
    except RunRefused as exc:
        raise _refused(exc) from exc
    _add_blocked_checks(result, user)
    return result


def _add_blocked_checks(result: dict, user: Any) -> None:
    from src.repositories import workflow_activations_repo
    from src.workflows import readiness

    run = result.get("run") or {}
    shown = result.get("console")
    definition = (shown or {}).get("definition")
    if shown is None or run.get("state") != "blocked" or not definition:
        return
    viewer = _viewer(user, run["artifact_id"])
    viewer_id = viewer.pop("viewer_id")
    owner = run["owner_user_id"]
    activation = workflow_activations_repo().get(run["activation_id"]) or {}
    shown["blocked_checks"] = [
        check.public(
            admin=viewer["admin"], owner=viewer_id == owner, manage=viewer["manage"], settings=viewer["settings"]
        )
        for check in readiness.pinned_connection_problems(run["artifact_id"], definition, owner, activation)
    ]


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


@router.post("/api/workflow-runs/{run_id}/rerun", status_code=201, response_model=RerunOut)
def rerun_failed_run(
    run_id: str,
    user: Any = Depends(get_current_user),
    _enabled: None = Depends(require_workflows_surface),
) -> dict:
    """Run a failed live run again from its failed step: a new live run takes over every step that succeeded, without approving it again, and runs the rest. The workflow's owner or an active deputy; once per run."""
    pub_access.require_person(user)
    try:
        result = engine_rerun.start_rerun(user=user, caller_user_id=human_id(user), run_id=run_id)
    except RunRefused as exc:
        raise _refused(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="workflow.run.rerun",
        resource=result["id"],
        params={
            "artifact_id": result["artifact_id"],
            "rerun_of_run_id": run_id,
            "taken_over": len(result["takes_over"]),
        },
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
            user_id=person,
            run_id=run_id,
            invocation_id=invocation_id,
            outcome=body.outcome,
            note=body.note,
            principal=user,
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
