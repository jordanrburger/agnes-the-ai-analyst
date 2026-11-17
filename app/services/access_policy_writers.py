from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException

from app.auth.token_scopes import ACCESS_POLICIES_SCOPE, job_audit_context
from src.data_apps.identity import service_account_of
from src.repositories import access_policy_writers_repo, data_app_jobs_repo, data_apps_repo, users_repo
from src.service_accounts import is_service_account


def refused(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": code, "message": message})


def active_writer_run(user: dict) -> dict:
    access_policy_writers_repo()
    context = job_audit_context(user)
    run_id = context.get("job_run_id")
    run = data_app_jobs_repo().get_run_by_id(str(run_id)) if run_id else None
    slug = context.get("data_app_slug")
    if not run or run.get("status") != "running" or run.get("app_slug") != slug:
        raise refused("job_run_not_running", "This job run has ended; the next run writes the policy.")
    account = users_repo().get_by_id(user["id"])
    app = data_apps_repo().get_by_slug(str(slug))
    if (
        not account
        or not is_service_account(account)
        or not account.get("active")
        or ACCESS_POLICIES_SCOPE not in (account.get("job_scopes") or [])
        or not app
        or app.get("id") != run.get("app_id")
        or app.get("trashed_at") is not None
        or service_account_of(app) != user["id"]
        or not isinstance(run.get("created_at"), datetime)
    ):
        raise refused("access_policy_writer_inactive", "This job no longer has an active policy writer identity.")
    return run


def require_writer_at_run_start(user: dict, table_id: str | None = None) -> None:
    run = active_writer_run(user)
    if not access_policy_writers_repo().allowed_at(user["id"], run["created_at"], table_id):
        raise refused(
            "access_policy_writer_required",
            "An admin must allow this service account to write the table's access policy before this run starts.",
        )
