from datetime import UTC, datetime
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.metrics import _first_inaccessible_table
from app.auth.access import is_admin_session, require_admin
from app.auth.dependencies import _get_db, get_current_user, require_person_credential
from app.auth.session_principal import PRINCIPAL_TYPES
from src.audit_helpers import client_kind_from_user, log_safe
from src.rbac import get_accessible_tables, table_not_in_stack_message
from src.repositories import metric_approvals_repo, metric_owners_repo, metric_repo, users_repo
from src.semantic.metric_approval import (
    approval_block,
    eligibility_findings,
    evaluate_approval,
    metric_table,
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

router = APIRouter(tags=["metrics"])

MAX_AGE_CEILING_S = 5 * 365 * 24 * 3600


class OwnerBody(BaseModel):
    owner: str = Field(min_length=1, max_length=320)


class ApprovalBody(BaseModel):
    contract: dict[str, Any]
    max_age_s: int = Field(ge=60, le=MAX_AGE_CEILING_S)
    expected_definition_hash: str = Field(min_length=1, max_length=128)


class RevokeBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class OwnerRef(BaseModel):
    user_id: str
    email: str | None = None


class OwnerAssignment(BaseModel):
    metric_id: str
    owner: OwnerRef
    assigned_by: str | None = None
    assigned_at: datetime


class ApprovalBlock(BaseModel):
    state: str
    reason: str | None = None
    approval_id: str | None = None
    definition_hash: str | None = None
    owner: OwnerRef | None = None
    approved_by: str | None = None
    approved_at: str | None = None
    admin_override: bool | None = None
    max_age_s: int | None = None
    contract: dict[str, Any] | None = None
    scope: str | None = None


class ApprovalCapabilities(BaseModel):
    can_manage: bool
    can_assign_owner: bool


class MetricApprovalRow(BaseModel):
    metric_id: str
    name: str | None = None
    display_name: str | None = None
    category: str | None = None
    table_name: str | None = None
    approval: ApprovalBlock
    capabilities: ApprovalCapabilities


class MetricApprovalList(BaseModel):
    metrics: list[MetricApprovalRow]
    count: int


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


def _has_person_credential(request: Request, user: Any) -> bool:
    try:
        require_person_credential(request, user)
    except HTTPException:
        return False
    return True


def _needs_attention(block: dict[str, Any], caller_id: str | None, is_admin: bool) -> bool:
    owner = block["owner"]
    if block["state"] == "lapsed":
        return True
    if owner is None:
        return is_admin
    return block["state"] == "none" and owner["user_id"] == caller_id


def _matches_state(state: str, block: dict[str, Any], caller_id: str | None, is_admin: bool) -> bool:
    if state == "all":
        return True
    if state == "unassigned":
        return block["owner"] is None
    if state == "attention":
        return _needs_attention(block, caller_id, is_admin)
    return block["state"] == state


@router.get("/api/metric-approvals", response_model=MetricApprovalList)
def list_metric_approvals(
    request: Request,
    owner: Literal["mine", "all"] = "mine",
    state: Literal["all", "approved", "lapsed", "none", "unassigned", "attention"] = "all",
    metric_id: str | None = None,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """List the metrics the caller can read with their approval state and what the caller may do to each.

    ``owner=mine`` (default) keeps metrics the caller owns; ``owner=all`` every readable metric.
    ``state`` narrows by approval state; ``attention`` is lapsed approvals plus metrics the caller
    owns that were never approved (admins also see unassigned ones). Ownership never grants table
    access: a metric on a table the caller cannot read is omitted.
    """
    owners = {row["metric_id"]: row for row in metric_owners_repo().list_all()}
    active: dict[str, list[dict[str, Any]]] = {}
    for approval in metric_approvals_repo().list_all_active():
        active.setdefault(approval["metric_id"], []).append(approval)
    accessible = get_accessible_tables(user, conn)
    allowed = None if accessible is None else set(accessible)
    person = _has_person_credential(request, user)
    caller_id = user.get("id") if isinstance(user, dict) else None
    admin = not isinstance(user, PRINCIPAL_TYPES) and is_admin_session(user)
    rows: list[dict[str, Any]] = []
    for metric in metric_repo().list():
        if metric_id is not None and metric["id"] != metric_id:
            continue
        if _first_inaccessible_table(metric, allowed) is not None:
            continue
        metric_owner = owners.get(metric["id"])
        if owner == "mine" and (metric_owner is None or metric_owner["owner_user_id"] != caller_id):
            continue
        block = evaluate_approval(metric, active.get(metric["id"], []), metric_owner)
        if not _matches_state(state, block, caller_id, admin):
            continue
        rows.append(
            {
                "metric_id": metric["id"],
                "name": metric.get("name"),
                "display_name": metric.get("display_name"),
                "category": metric.get("category"),
                "table_name": metric.get("table_name"),
                "approval": block,
                "capabilities": {
                    "can_manage": person and can_manage_approval(user, metric_owner),
                    "can_assign_owner": person and admin,
                },
            }
        )
    return {"metrics": rows, "count": len(rows)}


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
    return evaluate_approval(fresh, approvals.list_active(metric_id), owner)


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
