from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app import switches
from app.auth.token_scopes import ACCESS_POLICIES_PATH, ACCESS_POLICIES_SCOPE, job_audit_context, require_token_scope
from app.services.access_policy_writers import may_write_access_policy

SWITCH = "synced_row_rules"

router = APIRouter(tags=["access-policies"])


class AccessPolicyWrite(BaseModel):
    sql: str = Field(..., description="The table's whole access policy, as an admin would write it.")
    note: str = Field(..., min_length=1, description="Shown to admins next to the policy.")

    @field_validator("sql")
    @classmethod
    def _not_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a job never clears an access policy; send the policy SQL")
        return value


class AccessPolicyWriteResult(BaseModel):
    table_id: str
    updated: bool


def _refused(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": code, "message": message})


def _writer_check(user: dict, table_id: str):
    from src.repositories import data_app_jobs_repo

    run_id = user.get("job_run_id")
    slug = job_audit_context(user).get("data_app_slug")

    def check(existing: dict) -> None:
        run = data_app_jobs_repo().get_run_by_id(str(run_id)) if run_id else None
        if not run or run.get("status") != "running" or run.get("app_slug") != slug:
            raise _refused("job_run_not_running", "This job run has ended; the next run writes the policy.")
        if not may_write_access_policy(user["id"], table_id):
            raise _refused(
                "access_policy_writer_required",
                "An admin has not allowed this service account to write this table's access policy.",
            )

    return check


def _audit_extra(user: dict) -> dict[str, object]:
    from src.repositories import data_app_jobs_repo

    context: dict[str, object] = dict(job_audit_context(user))
    run_id = context.get("job_run_id")
    if run_id:
        context.update(data_app_jobs_repo().run_provenance(str(run_id)))
    return context


@router.put(ACCESS_POLICIES_PATH + "/{table_id}", response_model=AccessPolicyWriteResult)
def write_access_policy(
    table_id: str,
    payload: AccessPolicyWrite,
    background: BackgroundTasks,
    user: dict = Depends(require_token_scope(ACCESS_POLICIES_SCOPE)),
):
    """Replace a table's access policy from a job run, with the same checks as an admin's edit."""
    if not switches.switch_value(SWITCH):
        raise HTTPException(
            status_code=409,
            detail={"error": "synced_row_rules_disabled", "message": "Synced row rules are switched off."},
        )
    from app.api.admin import UpdateTableRequest, apply_table_update

    _, updated = apply_table_update(
        table_id,
        UpdateTableRequest(access_policy_sql=payload.sql, access_policy_note=payload.note),
        background,
        user,
        under_lock=_writer_check(user, table_id),
        audit_extra=_audit_extra(user),
    )
    return AccessPolicyWriteResult(table_id=table_id, updated=updated)
