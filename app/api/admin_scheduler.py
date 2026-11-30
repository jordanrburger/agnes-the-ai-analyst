from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.auth.access import require_admin

router = APIRouter(prefix="/api/admin/scheduler", tags=["admin"])


class SchedulerResult(BaseModel):
    state: Literal["ok", "failed", "off"] = Field(
        description="off: the job's feature is turned off on this server, as the app answered the scheduler or the "
        "job reported; a call that found the previous run still going counts as ok."
    )
    at: datetime
    error: str | None = Field(default=None, description="The start of the error; null when the run was ok.")
    source: Literal["scheduler", "job"] = Field(
        description="scheduler: the scheduler's own call to the app; job: the newest finished job of the row's kind, "
        "whoever started it (the scheduler, an admin or a workflow), so it is the job's health, not one tick's; "
        "or, as a failure, a job of that kind due for more than an hour that no worker has claimed (no job_id, at = "
        "when it became due)."
    )
    job_id: str | None = None


class SchedulerProblem(BaseModel):
    title: str
    body: str | None = None
    url: str | None = Field(default=None, description="The caller's own open Inbox item, when they have one.")


class SchedulerJobRow(BaseModel):
    name: str = Field(description="The scheduler row's id.")
    label: str
    area: str
    schedule: str = Field(description="The row's schedule as the scheduler reads it; daily times are UTC.")
    kind: str | None = Field(default=None, description="The job kind the row starts, when it queues one.")
    last_run_at: datetime | None = Field(default=None, description="When the scheduler last fired the row.")
    last_result: SchedulerResult | None = None
    last_failure: SchedulerResult | None = None
    problem: SchedulerProblem | None = Field(
        default=None, description="The open service problem the job reported to the admins, if any."
    )


class SchedulerJobsOut(BaseModel):
    reported: bool = Field(description="False until the scheduler has written its status where the app can read it.")
    seen_at: datetime | None = Field(default=None, description="When the scheduler last reported.")
    stale: bool = Field(description="True when the scheduler has not reported for more than 5 minutes.")
    rows: list[SchedulerJobRow]


@router.get("/jobs", response_model=SchedulerJobsOut)
def list_scheduler_jobs(user: dict = Depends(require_admin)) -> Any:
    """Agnes's built-in jobs, one row per scheduler row: its schedule, last run, last result and last failure."""
    from app.services.scheduler_jobs import scheduler_jobs

    return scheduler_jobs(user.get("id") if isinstance(user, dict) else None)
