from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app import switches
from app.auth.token_scopes import ACCESS_POLICIES_PATH, ACCESS_POLICIES_SCOPE, job_audit_context, require_token_scope
from app.services.access_policy_writers import require_writer_at_run_start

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


def _writer_check(user: dict, table_id: str):
    from src.repositories import access_policy_writers_repo

    access_policy_writers_repo()

    def check(existing: dict) -> None:
        require_writer_at_run_start(user, table_id)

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


class AccessPolicyContextRequest(BaseModel):
    mapping_table_ids: list[str] = Field(default_factory=list, max_length=1000)
    full_access_group: str | None = Field(None, min_length=1, max_length=120)


class AccessPolicyGroupContext(BaseModel):
    exists: bool
    owned_by_caller: bool


class AccessPolicyContext(BaseModel):
    last_sync: dict[str, datetime | None]
    full_access_group: AccessPolicyGroupContext | None


@router.post(ACCESS_POLICIES_PATH + "/context", response_model=AccessPolicyContext)
def access_policy_context(
    payload: AccessPolicyContextRequest,
    user: dict = Depends(require_token_scope(ACCESS_POLICIES_SCOPE)),
):
    """Read mapping synchronization times and one group's existence and ownership, without rows or members."""
    if not switches.switch_value(SWITCH):
        raise HTTPException(
            status_code=409,
            detail={"error": "synced_row_rules_disabled", "message": "Synced row rules are switched off."},
        )
    from src.repositories import sync_state_repo, table_registry_repo, user_groups_repo
    from src.sync_state_key import fetch_sync_state_row_for_registry_row

    require_writer_at_run_start(user)
    last_sync: dict[str, datetime | None] = {}
    registry = table_registry_repo()
    states = sync_state_repo()
    for table_id in dict.fromkeys(payload.mapping_table_ids):
        row = registry.get(table_id)
        value = None
        if row and row.get("policy_mapping"):
            state = fetch_sync_state_row_for_registry_row(row, states.get_table_state) or {}
            value = state.get("last_sync")
        last_sync[table_id] = value.astimezone(UTC) if isinstance(value, datetime) and value.tzinfo else None
    group = None
    if payload.full_access_group is not None:
        found = user_groups_repo().get_by_name(payload.full_access_group)
        group = AccessPolicyGroupContext(
            exists=found is not None,
            owned_by_caller=found is not None and found.get("owner_id") == user["id"],
        )
    return AccessPolicyContext(last_sync=last_sync, full_access_group=group)
