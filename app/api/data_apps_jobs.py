from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import (
    OwnerNotFoundError,
    ServiceAccountUnavailableError,
    _feature_gate,
    _get_row_or_404,
    _reject_linked,
    _require_app_editor,
    _runner_http_error,
)
from app.api.server_config_layout import setting_path
from app.auth.dependencies import get_current_user, reject_keboola_header_credential
from app.services import data_app_jobs as jobs_service
from app.switches import get_switch
from src.data_apps import jobs as grammar
from src.data_apps.runner_client import RunnerError, RunnerUnavailable
from src.workflows import param_schema

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])

_RUN_ID = re.compile(r"[0-9a-f]{32}")

RunStatus = Literal["running", "succeeded", "failed", "timed_out", "lost"]


class DataAppJobRunWorkflowOut(BaseModel):
    """The workflow run that started a job run."""

    artifact_id: str
    title: str
    run_id: str
    url: str = Field(description="The workflow's page, opened on that run.")


class DataAppJobRunOut(BaseModel):
    """One run of an App job: a one-off container started from the app's deployed code."""

    id: str
    job: str = Field(description="The name of the job in the app's `agnes-config/jobs.json`.")
    status: RunStatus = Field(
        description="`running`, `succeeded` (exit code 0), `failed`, `timed_out` (stopped at the job's "
        "`timeout_s`, exit code 124 when the time limit ended it) or `lost` (its container was gone before it "
        "finished)."
    )
    started_at: datetime
    finished_at: datetime | None = None
    exit_code: int | None = Field(default=None, description="The command's exit code once the run finished.")
    summary: str = Field(description="The last line the run printed, at most 200 characters, or why it did not start.")
    triggered_by: str = Field(
        description="Server-recorded origin: `schedule`, a person's id, `workflow:<run_id>`, "
        "or `workflow:instance:<owner_id>:<run_id>` for a live service workflow."
    )
    triggered_by_email: str | None = Field(default=None, description="The email of the person who started it.")
    started_by: str = Field(
        default="",
        description="Who started it, in words: `The schedule`, the person's email, `Workflow <name>` when you may "
        "open that workflow's run, otherwise `A workflow`.",
    )
    started_by_workflow: DataAppJobRunWorkflowOut | None = Field(
        default=None, description="The workflow run that started it, only when you may open it."
    )
    deployment_id: str | None = Field(default=None, description="The deployment whose code and jobs file it ran.")
    timeout_s: int = Field(description="How long the run may take before it is stopped, in seconds.")
    params: dict[str, Any] = Field(
        default_factory=dict,
        description="The params the run was started with, as the job got them in `/data/params.json`; empty "
        "when it got none. Params are not secret.",
    )


class DataAppJobRunDetailOut(DataAppJobRunOut):
    """One run of an App job with what it printed."""

    log_tail: str = Field(description="The last 64 KiB the run printed on stdout and stderr.")
    container_name: str


class DataAppJobOut(BaseModel):
    """One job an app's deployed `agnes-config/jobs.json` declares."""

    name: str
    command: str = Field(description="What the job's container runs with its shell, in the app's code directory.")
    schedule: str = Field(description="When it runs: `every Nm`, `every Nh`, `daily HH:MM`, `cron ...` or `manual`.")
    schedule_words: str = Field(description="The schedule in words, for example `Every day at 05:00 UTC`.")
    timeout_s: int
    params: dict[str, Any] | None = Field(
        default=None,
        description="The params the job takes, as a JSON Schema object compiled from the `params` of its entry in "
        "`jobs.json`: each property is text, a number, yes or no, a choice (`enum`), a date (`format: date`), a "
        "list or an object, with its help as `description`; `required` lists the ones a run must pass. Null when "
        "the job takes none.",
    )
    deployment_id: str | None = Field(default=None, description="The deployment that last applied the job.")
    defined_at: datetime | None = Field(
        default=None, description="When the job first appeared with this schedule; null for a draft's job."
    )
    applies_after_publish: bool = Field(
        default=False, description="A draft's job with a schedule: the schedule applies once the draft is published."
    )
    next_run_at: datetime | None = Field(
        default=None,
        description="When the schedule starts it next, a hint; null for a `manual` job, while jobs are switched off "
        "or while the app is stopped, failed or not deployed.",
    )
    last_run: DataAppJobRunOut | None = None


class DataAppJobRunIn(BaseModel):
    """What a manual run of a job starts with."""

    params: dict[str, Any] | None = Field(
        default=None,
        description="Values for the params the job declares, by name. Each is checked against the job's `params`: "
        "a name the job does not declare, a missing required param or a wrong type is refused with `422`. Params "
        "are not secret; credentials belong in the app's secrets.",
    )


class DataAppJobsOut(BaseModel):
    """An app's jobs, each with its last run."""

    data: list[DataAppJobOut]
    has_more: bool = False
    next_cursor: str | None = None
    jobs_file_error: str | None = Field(
        default=None, description="For a draft: why its `agnes-config/jobs.json` could not be read, when it could not."
    )
    enabled: bool = Field(
        description="Whether jobs run on this instance (the App jobs switch); while it is off the jobs are listed "
        "but none is started."
    )


class DataAppJobRunsOut(BaseModel):
    """One page of a job's runs, newest first."""

    data: list[DataAppJobRunOut]
    has_more: bool
    next_cursor: str | None = None


def jobs_disabled() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "data_app_jobs_disabled",
            "message": "App jobs are switched off on this instance; an admin turns them on in Instance settings.",
            "setting_href": setting_path(".".join(get_switch(grammar.JOBS_SWITCH).config_keys)),
        },
    )


def _editable_row(slug: str, user: dict) -> dict:
    _feature_gate()
    row = _get_row_or_404(slug)
    _require_app_editor(user, row)
    _reject_linked(row)
    return row


def _job_or_404(row: dict, name: str) -> dict:
    job = jobs_service.job_of(row, name)
    if job is None:
        raise HTTPException(status_code=404, detail="data_app_job_not_found")
    return job


@router.get("/{slug}/jobs", response_model=DataAppJobsOut)
async def list_data_app_jobs(slug: str, user: dict = Depends(get_current_user)):
    """The jobs the app's deployed `agnes-config/jobs.json` declares, each with its last run.

    The app's owner, its Collaborators and admins. The list follows the deployed version: a deploy or a rollback
    replaces it with the jobs of the code it deploys. For a draft it follows the draft's latest commit, a job's
    schedule is marked `applies_after_publish` and the draft's jobs are never scheduled.
    """
    row = _editable_row(slug, user)
    return await run_in_threadpool(jobs_service.jobs_payload, row, user)


@router.post(
    "/{slug}/jobs/{name}/runs",
    status_code=202,
    response_model=DataAppJobRunOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
async def start_data_app_job_run(
    slug: str,
    name: str,
    body: DataAppJobRunIn | None = Body(default=None),
    user: dict = Depends(get_current_user),
):
    """Start one run of a job now, outside its schedule.

    The app's owner, its Collaborators and admins. Answers `202` with the run while its container starts; read it
    back with `GET .../runs/{run_id}`, which shows it finished within about a minute of its container exiting.
    `params` are checked against the job's declared params: `422 data_app_job_params_invalid` with the problems
    when a name is unknown, a required param is missing or a value has the wrong type.
    `409 data_app_job_running` while a run of the job is running, `409 data_app_jobs_disabled` while the App jobs
    switch is off, `409 data_app_not_deployed` before the app's first deploy, `409 data_app_not_running` while the app is stopped or failed, `409 service_account_unavailable`
    when the app runs as a deactivated service account. A draft runs the job once from its latest commit as the
    app's owner, never as a service account, with `AGNES_RUN_MODE=draft`; anything the job sends outside Agnes
    happens for real.
    """
    row = _editable_row(slug, user)
    if not grammar.jobs_enabled():
        raise jobs_disabled()
    job = await run_in_threadpool(_job_or_404, row, name)
    is_draft = bool(row.get("is_draft"))
    params, problems = param_schema.check_values(job.get("params"), body.params if body else None)
    if params is None:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "data_app_job_params_invalid",
                "message": "The params do not fit what the job declares: " + "; ".join(problems),
                "problems": problems,
            },
        )
    if not is_draft and not row.get("deployed_sha"):
        raise HTTPException(
            status_code=409,
            detail={"error": "data_app_not_deployed", "message": "Deploy the app before you run its jobs."},
        )
    if not (jobs_service.draft_startable(row) if is_draft else jobs_service.schedulable(row)):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "data_app_not_running",
                "message": "The app is stopped or failed; start or redeploy it before you run its jobs.",
            },
        )
    try:
        run = await run_in_threadpool(
            lambda: jobs_service.start_run(row, job, triggered_by=user["id"], actor_id=user["id"], params=params)
        )
    except jobs_service.JobRunning as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "data_app_job_running",
                "job": name,
                "message": "A run of this job is still running; wait for it to finish.",
            },
        ) from exc
    except ServiceAccountUnavailableError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "service_account_unavailable",
                "service_account_id": exc.account_id,
                "message": "The service account this app runs as is deactivated or gone.",
            },
        ) from exc
    except jobs_service.DraftOwnerIsServiceAccount as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "draft_owner_is_service_account",
                "message": "A draft never runs with a service account's access; its owner must be a person.",
            },
        ) from exc
    except jobs_service.JobIdentityInactive as exc:
        raise HTTPException(
            status_code=409,
            detail={"error": "data_app_owner_inactive", "message": "The app's owner is deactivated."},
        ) from exc
    except OwnerNotFoundError as exc:
        raise HTTPException(status_code=500, detail="owner_not_found") from exc
    except (RunnerUnavailable, RunnerError) as exc:
        raise _runner_http_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await run_in_threadpool(jobs_service.run_payload, run)


@router.get("/{slug}/jobs/{name}/runs", response_model=DataAppJobRunsOut)
async def list_data_app_job_runs(
    slug: str,
    name: str,
    limit: int = Query(grammar.RUNS_LIST_DEFAULT, ge=1, le=grammar.RUNS_KEEP),
    cursor: str | None = Query(None, description="`next_cursor` of the previous page."),
    user: dict = Depends(get_current_user),
):
    """A job's runs, newest first; the last 50 runs of each job are kept.

    The app's owner, its Collaborators and admins. Each run carries its state, exit code and the last line it
    printed; `GET .../runs/{run_id}` adds what it printed.
    """
    row = _editable_row(slug, user)
    await run_in_threadpool(_job_or_404, row, name)
    if cursor is not None and not _RUN_ID.fullmatch(cursor):
        raise HTTPException(status_code=422, detail="invalid_cursor")
    return await run_in_threadpool(
        lambda: jobs_service.runs_payload(row, name, limit=limit, cursor=cursor, viewer=user)
    )


@router.get("/{slug}/jobs/{name}/runs/{run_id}", response_model=DataAppJobRunDetailOut)
async def get_data_app_job_run(slug: str, name: str, run_id: str, user: dict = Depends(get_current_user)):
    """One run of a job with the last 64 KiB it printed.

    The app's owner, its Collaborators and admins.
    """
    row = _editable_row(slug, user)
    run = await run_in_threadpool(jobs_service.run_detail, row, name, run_id, user)
    if run is None:
        raise HTTPException(status_code=404, detail="data_app_job_run_not_found")
    return run
