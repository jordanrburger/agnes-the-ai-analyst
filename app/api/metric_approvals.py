from datetime import UTC, datetime
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.metric_catalog_models import ApprovalBlock, OwnerRef
from app.api.metrics import _first_inaccessible_table
from app.auth.access import is_admin_session, require_admin
from app.auth.dependencies import _get_db, get_current_user, require_person_credential
from app.auth.session_principal import PRINCIPAL_TYPES
from src.audit_helpers import client_kind_from_user, log_safe
from src.rbac import get_accessible_tables, table_not_in_stack_message
from src.repositories import (
    metric_approvals_repo,
    metric_execution_policies_repo,
    metric_owners_repo,
    metric_repo,
    users_repo,
)
from src.semantic.metric_approval import (
    approval_block,
    approver_emails,
    eligibility_findings,
    evaluate_approval,
    metric_table,
    policy_fields,
    table_findings,
)
from src.semantic.metric_contract import (
    ContractInvalid,
    Finding,
    definition_hash,
    definition_snapshot,
    normalize_contract,
    prefill_contract,
)


def require_metric_governance() -> None:
    from app.instance_config import get_metric_governance_enabled

    if not get_metric_governance_enabled():
        raise HTTPException(
            status_code=404,
            detail={"code": "feature_disabled", "message": "metric governance is turned off on this instance"},
        )


router = APIRouter(tags=["metrics"], dependencies=[Depends(require_metric_governance)])

MAX_AGE_CEILING_S = 5 * 365 * 24 * 3600


class OwnerBody(BaseModel):
    owner: str = Field(min_length=1, max_length=320)


class ApprovalBody(BaseModel):
    contract: dict[str, Any]
    max_age_s: int = Field(ge=60, le=MAX_AGE_CEILING_S)
    expected_definition_hash: str = Field(min_length=1, max_length=128)


class PolicyBody(BaseModel):
    refresh_on_open: bool | None = None
    filterable_dimensions: list[str] | None = Field(default=None, max_length=8)
    reader_time_range: bool | None = None


class RevokeBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class OwnerAssignment(BaseModel):
    metric_id: str
    owner: OwnerRef
    assigned_by: str | None = None
    assigned_at: datetime


class ApprovalFinding(BaseModel):
    path: str
    code: str
    message: str


class ApprovalPreview(BaseModel):
    metric_id: str
    owner: OwnerRef | None = None
    contract: dict[str, Any]
    definition_hash: str
    metric_definition_hash: str
    eligible: bool
    findings: list[ApprovalFinding]
    canonical_sql: str | None = None
    warnings: list[str]


def _coded(status_code: int, code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


def _findings_error(findings: list[Finding]) -> HTTPException:
    return _coded(
        422,
        "metric_not_eligible",
        "the metric cannot be approved with this contract",
        findings=[f.as_dict() for f in findings],
    )


def _load_metric(metric_id: str) -> dict[str, Any]:
    metric = metric_repo().get(metric_id)
    if metric is None:
        raise HTTPException(status_code=404, detail=f"Metric '{metric_id}' not found")
    return metric


def can_manage_approval(user: Any, owner: dict[str, Any] | None) -> bool:
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
        return False
    if is_admin_session(user):
        return True
    return owner is not None and user.get("id") == owner["owner_user_id"]


def _authorize(user: Any, metric: dict[str, Any], owner: dict[str, Any] | None, conn: Any) -> None:
    if not can_manage_approval(user, owner):
        raise _coded(403, "approval_forbidden", "only the metric owner or an admin can manage its approval")
    accessible = get_accessible_tables(user, conn)
    denial = _first_inaccessible_table(metric, None if accessible is None else set(accessible))
    if denial is not None:
        raise HTTPException(status_code=403, detail=table_not_in_stack_message(denial))


def _today():
    return datetime.now(UTC).date()


def _resolve_owner(reference: str) -> dict[str, Any]:
    users = users_repo()
    row = users.get_by_id(reference) or users.get_by_email_ci(reference)
    if row is None or row.get("active") is False:
        raise _coded(404, "owner_not_found", "no active user matches that email or id")
    return row


@router.put(
    "/api/admin/metric-owners/{metric_id:path}",
    response_model=OwnerAssignment,
    dependencies=[Depends(require_person_credential)],
)
def assign_metric_owner(
    metric_id: str,
    body: OwnerBody,
    user: dict = Depends(require_admin),
):
    """Assign (or replace) the owner of a metric (admin only)."""
    owners = metric_owners_repo()
    _load_metric(metric_id)
    target = _resolve_owner(body.owner)
    previous = owners.get(metric_id)
    row = owners.set(metric_id, target["id"], user.get("id"))
    log_safe(
        user_id=user.get("id"),
        action="metric.owner_assign",
        resource=f"metric:{metric_id}"[:256],
        params={
            "owner_user_id": target["id"],
            "previous_owner_user_id": previous["owner_user_id"] if previous else None,
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return {
        "metric_id": metric_id,
        "owner": {"user_id": row["owner_user_id"], "email": row.get("owner_email")},
        "assigned_by": row["assigned_by"],
        "assigned_at": row["assigned_at"],
    }


@router.delete(
    "/api/admin/metric-owners/{metric_id:path}", status_code=204, dependencies=[Depends(require_person_credential)]
)
def remove_metric_owner(
    metric_id: str,
    user: dict = Depends(require_admin),
):
    """Remove the owner of a metric (admin only). Existing approvals are kept."""
    owners = metric_owners_repo()
    previous = owners.get(metric_id)
    if previous is None:
        raise _coded(404, "owner_not_set", "the metric has no owner")
    owners.delete(metric_id)
    log_safe(
        user_id=user.get("id"),
        action="metric.owner_remove",
        resource=f"metric:{metric_id}"[:256],
        params={"previous_owner_user_id": previous["owner_user_id"]},
        result="success",
        client_kind=client_kind_from_user(user),
    )


@router.get("/api/metric-approvals/{metric_id:path}/preview", response_model=ApprovalPreview)
def preview_metric_approval(
    metric_id: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Prefill an approval contract from the metric row so the approver can review and edit it.

    ``definition_hash`` is the hash of the prefilled contract; ``metric_definition_hash``
    covers the metric row alone and is accepted as ``expected_definition_hash`` when the
    contract is edited before approving. Prefilled predicates come from the metric's
    ``filters`` and must be compared with ``canonical_sql`` before approving.
    """
    metric = _load_metric(metric_id)
    owner = metric_owners_repo().get(metric_id)
    _authorize(user, metric, owner, conn)
    table = metric_table(metric)
    prefilled = prefill_contract(metric, table["id"] if table else None)
    normalized, findings = eligibility_findings(metric, prefilled, _today())
    return {
        "metric_id": metric_id,
        "owner": {"user_id": owner["owner_user_id"], "email": owner.get("owner_email")} if owner else None,
        "contract": normalized or prefilled,
        "definition_hash": definition_hash(metric, normalized or prefilled),
        "metric_definition_hash": definition_hash(metric, None),
        "eligible": normalized is not None and not findings,
        "findings": [f.as_dict() for f in findings],
        "canonical_sql": metric.get("sql"),
        "warnings": [
            (
                "required_predicates were prefilled from the metric's filters and may be incomplete; "
                "compare them with canonical_sql, which can hold predicates the filters omit."
            ),
            "grains is empty: no time breakdown is approved until grains are listed.",
        ],
    }


@router.put("/api/metric-approvals/{metric_id:path}/policy", response_model=ApprovalBlock)
def set_metric_policy(
    metric_id: str,
    body: PolicyBody,
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Set the live execution policy of a metric (owner or admin): whether reports refresh its numbers when a reader opens them, which approved dimensions readers may filter by, and whether readers may narrow the time range.

    Send only the fields to change. `filterable_dimensions` must be a subset
    of the dimensions of the metric's approved contract. The policy sits
    outside the definition hash: changing it never invalidates an approval or
    a verified number, and it is checked again at admission and by the worker
    when a refresh or a filtered run executes.
    """
    policies = metric_execution_policies_repo()
    metric = _load_metric(metric_id)
    owner = metric_owners_repo().get(metric_id)
    _authorize(user, metric, owner, conn)
    previous = policies.get(metric_id)
    if body.refresh_on_open is None and body.filterable_dimensions is None and body.reader_time_range is None:
        raise _coded(422, "policy_empty", "send at least one policy field")
    if body.filterable_dimensions is not None:
        approved = (approval_block(metric).get("contract") or {}).get("dimensions") or []
        unknown = sorted(set(body.filterable_dimensions) - set(approved))
        if unknown or len(set(body.filterable_dimensions)) != len(body.filterable_dimensions):
            raise _coded(
                422,
                "dimension_not_approved",
                "filterable_dimensions must be unique dimensions of the approved contract"
                + (f"; not approved: {', '.join(unknown)}" if unknown else ""),
            )
    if body.refresh_on_open is not None:
        policies.set_refresh_on_open(metric_id, body.refresh_on_open, user["id"])
    if body.filterable_dimensions is not None or body.reader_time_range is not None:
        current = policies.get(metric_id) or {}
        policies.set_filter_policy(
            metric_id,
            sorted(body.filterable_dimensions)
            if body.filterable_dimensions is not None
            else list(current.get("filterable_dimensions") or []),
            body.reader_time_range if body.reader_time_range is not None else bool(current.get("reader_time_range")),
            user["id"],
        )
    after = policies.get(metric_id) or {}
    log_safe(
        user_id=user.get("id"),
        action="metric.policy_update",
        resource=f"metric:{metric_id}"[:256],
        params={
            "refresh_on_open": bool(after.get("refresh_on_open")),
            "previous_refresh_on_open": bool(previous and previous["refresh_on_open"]),
            "filterable_dimensions": list(after.get("filterable_dimensions") or []),
            "previous_filterable_dimensions": list((previous or {}).get("filterable_dimensions") or []),
            "reader_time_range": bool(after.get("reader_time_range")),
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return approval_block(metric)


@router.put("/api/metric-approvals/{metric_id:path}", response_model=ApprovalBlock)
def approve_metric(
    metric_id: str,
    body: ApprovalBody,
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Approve a metric under an explicit contract (owner or admin).

    Creates a new immutable approval. Answers 409 ``definition_changed`` when
    ``expected_definition_hash`` matches neither the hash of the live metric with
    this contract nor the hash of the live metric alone, and 422 when the contract
    is invalid or does not compile against the metric's registered table.
    """
    approvals = metric_approvals_repo()
    metric = _load_metric(metric_id)
    owner = metric_owners_repo().get(metric_id)
    _authorize(user, metric, owner, conn)
    if owner is None:
        raise _coded(409, "owner_required", "assign an owner to the metric before approving it")
    try:
        normalized = normalize_contract(body.contract)
    except ContractInvalid as e:
        raise _findings_error(e.findings) from None
    current_hash = definition_hash(metric, normalized)
    metric_hash = definition_hash(metric, None)
    if body.expected_definition_hash not in (current_hash, metric_hash):
        raise _coded(
            409,
            "definition_changed",
            "the metric changed since it was reviewed",
            current_definition_hash=current_hash,
            metric_definition_hash=metric_hash,
        )
    findings = table_findings(metric, normalized, _today())
    if findings:
        raise _findings_error(findings)
    admin_override = user["id"] != owner["owner_user_id"]
    approval = approvals.create(
        metric_id=metric_id,
        definition_hash=current_hash,
        definition=definition_snapshot(metric, normalized),
        contract=normalized,
        owner_user_id=owner["owner_user_id"],
        approved_by=user["id"],
        admin_override=admin_override,
        max_age_s=body.max_age_s,
    )
    log_safe(
        user_id=user.get("id"),
        action="metric.approve",
        resource=f"metric:{metric_id}"[:256],
        params={
            "approval_id": approval["id"],
            "definition_hash": current_hash,
            "admin_override": admin_override,
            "max_age_s": body.max_age_s,
            "owner_user_id": owner["owner_user_id"],
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )
    fresh = metric_repo().get(metric_id) or metric
    active = approvals.list_active(metric_id)
    policy = metric_execution_policies_repo().get(metric_id)
    return evaluate_approval(fresh, active, owner, approver_emails(active), **policy_fields(policy))


@router.post("/api/metric-approvals/{metric_id:path}/revoke", response_model=ApprovalBlock)
def revoke_metric_approval(
    metric_id: str,
    body: RevokeBody,
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Revoke the metric's current approval (owner or admin)."""
    approvals = metric_approvals_repo()
    metric = _load_metric(metric_id)
    owner = metric_owners_repo().get(metric_id)
    _authorize(user, metric, owner, conn)
    revoked = approvals.revoke_active(metric_id, user["id"], body.reason)
    if not revoked:
        raise _coded(404, "no_active_approval", "the metric has no approval to revoke")
    log_safe(
        user_id=user.get("id"),
        action="metric.revoke",
        resource=f"metric:{metric_id}"[:256],
        params={"approval_ids": revoked, "reason_chars": len(body.reason)},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return approval_block(metric)
