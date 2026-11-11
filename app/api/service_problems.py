from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import switches
from app.auth.token_scopes import SERVICE_PROBLEMS_PATH, SERVICE_PROBLEMS_SCOPE, job_audit_context, require_token_scope
from app.services import service_problems as problems_service
from app.services.service_problems import InvalidProblems, Problem

SWITCH = "synced_row_rules"

router = APIRouter(tags=["service-problems"])


class ServiceProblem(BaseModel):
    key: str = Field(
        ...,
        max_length=100,
        description="Stable id of the problem within this account, e.g. run_failed or role_left_out:<role>.",
    )
    title: str = Field(..., max_length=problems_service.TITLE_MAX, description="One line shown to admins.")
    body: str | None = Field(None, max_length=problems_service.BODY_MAX, description="Details shown to admins.")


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


@router.put(SERVICE_PROBLEMS_PATH, response_model=ServiceProblemsResult)
def report_service_problems(
    payload: ServiceProblemsReport, user: dict = Depends(require_token_scope(SERVICE_PROBLEMS_SCOPE))
):
    """Tell every admin about this account's current problems, once per problem; closes the ones no longer reported."""
    if not switches.switch_value(SWITCH):
        raise HTTPException(
            status_code=409,
            detail={"error": "synced_row_rules_disabled", "message": "Service problem reports are switched off."},
        )
    try:
        report = problems_service.report_problems(
            f"service-account:{user['id']}",
            [Problem(p.key, p.title, p.body) for p in payload.problems],
            complete=payload.complete,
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
