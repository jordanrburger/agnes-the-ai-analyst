from __future__ import annotations

import hashlib
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import switches
from app.auth.token_scopes import SERVICE_PROBLEMS_PATH, SERVICE_PROBLEMS_SCOPE, job_audit_context, require_token_scope
from app.services import service_problems as problems_service
from app.services.service_problems import InvalidProblems, Problem

SWITCH = "data_app_jobs"

logger = logging.getLogger(__name__)
router = APIRouter(tags=["service-problems"])


class ServiceProblem(BaseModel):
    key: str = Field(
        ...,
        max_length=100,
        description="Stable id of the problem within this job, e.g. run_failed or table_skipped:<table>.",
    )
    title: str = Field(..., max_length=problems_service.TITLE_MAX, description="One line shown to admins.")
    body: str | None = Field(None, max_length=problems_service.BODY_MAX, description="Details shown to admins.")
    run_failure: bool = Field(
        False,
        description="This problem describes this run failing. For a child job of an instance workflow, "
        "it is shown on the workflow's own alert, opened now unless one is already open, and the workflow "
        "reports how the run ended on that same alert; this report closes no earlier problems. "
        "Other problems and jobs keep their own reports.",
    )


class ServiceProblemsReport(BaseModel):
    problems: list[ServiceProblem] = Field(..., max_length=problems_service.MAX_PROBLEMS)
    complete: bool = Field(
        True,
        description="True: this is every current problem, so any other open one is closed. "
        "False: the run did not check everything, so nothing is closed.",
    )


class ServiceProblemsResult(BaseModel):
    open: list[str]
    new: list[str]
    handled: list[str]


def _label(user: dict) -> str:
    return str(user.get("name") or user.get("email") or user["id"])


def _source(user: dict) -> str:
    source = f"service-account:{user['id']}"
    run_id = user.get("job_run_id")
    if not run_id:
        return source
    from src.repositories import data_app_jobs_repo

    run = data_app_jobs_repo().get_run_by_id(str(run_id))
    if not run:
        return source
    job = hashlib.sha256(f"{run['app_slug']}:{run['job_name']}".encode()).hexdigest()[:16]
    return f"{source}:{job}"


def _alert_workflow(job_run_id: str, problems: list[Problem]) -> None:
    from src.workflows import instance_watch

    try:
        instance_watch.report_job_failure(job_run_id, problems)
    except Exception:
        logger.warning("the failure job run %s reported was not passed to its workflow", job_run_id, exc_info=True)


@router.put(SERVICE_PROBLEMS_PATH, response_model=ServiceProblemsResult)
def report_service_problems(
    payload: ServiceProblemsReport, user: dict = Depends(require_token_scope(SERVICE_PROBLEMS_SCOPE))
):
    """Tell every admin about this account's current problems, once per problem; closes the ones no longer reported."""
    if not switches.switch_value(SWITCH):
        raise HTTPException(
            status_code=409,
            detail={"error": "data_app_jobs_disabled", "message": "App jobs are switched off."},
        )
    try:
        clean = problems_service.validated([Problem(p.key, p.title, p.body) for p in payload.problems])
        delegated = False
        if any(p.run_failure for p in payload.problems) and user.get("job_run_id"):
            from app.services.data_app_jobs import instance_workflow_job_run_ids

            run_id = str(user["job_run_id"])
            delegated = run_id in instance_workflow_job_run_ids([run_id])
            if delegated:
                _alert_workflow(
                    run_id,
                    [p for p, sent in zip(clean, payload.problems, strict=True) if sent.run_failure],
                )
        report = problems_service.report_problems(
            _source(user),
            [
                problem
                for problem, payload_problem in zip(clean, payload.problems, strict=True)
                if not (delegated and payload_problem.run_failure)
            ],
            complete=payload.complete and not delegated,
            label=_label(user),
            url=f"/admin/service-accounts/{user['id']}",
        )
    except InvalidProblems as exc:
        raise HTTPException(status_code=422, detail={"error": "service_problem_invalid", "message": str(exc)}) from exc
    if report.new or report.handled:
        from src.audit_helpers import log_safe

        log_safe(
            user_id=user["id"],
            action="service_problem.report",
            resource=f"service_account:{user['id']}",
            params={
                "new": report.new,
                "handled": report.handled,
                "open": len(report.open),
                **job_audit_context(user),
            },
        )
    return ServiceProblemsResult(open=report.open, new=report.new, handled=report.handled)
