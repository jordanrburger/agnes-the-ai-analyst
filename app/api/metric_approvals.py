from datetime import UTC, datetime
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from app.api.metric_catalog_models import ApprovalBlock, OwnerRef
from app.api.metrics import _first_inaccessible_table
from app.auth.access import is_admin_session, require_admin
from app.auth.dependencies import _get_db, get_current_user, require_person_credential
from app.auth.session_principal import PRINCIPAL_TYPES
from src.audit_helpers import client_kind_from_user, log_safe
from src.rbac import get_accessible_tables, table_not_in_stack_message
from src.repositories import (
    certified_queries_repo,
    metric_approvals_repo,
    metric_execution_policies_repo,
    metric_owners_repo,
    metric_reference_links_repo,
    metric_repo,
    users_repo,
)
from src.repositories.metric_reference_links_pg import ReferenceNotCurrent
from src.semantic import metric_reference
from src.semantic.certified_query import CertifiedQueryError
from src.semantic.execution_category import execution_failure_category
from src.semantic.metric_approval import (
    approval_block,
    eligibility_findings,
    metric_table,
    policy_fields,
    table_findings,
    time_column_type_findings,
)
from src.semantic.metric_compiler import CompileError, compile_invalid_time_check, compile_metric_request
from src.semantic.metric_contract import (
    ContractInvalid,
    Finding,
    definition_hash,
    definition_snapshot,
    normalize_contract,
    prefill_contract,
)


def require_metric_governance(user: Any = Depends(get_current_user)) -> None:
    from app.instance_config import get_metric_governance_enabled

    if not get_metric_governance_enabled():
        raise HTTPException(
            status_code=404,
            detail={"code": "feature_disabled", "message": "metric governance is turned off on this instance"},
        )


router = APIRouter(tags=["metrics"], dependencies=[Depends(require_metric_governance)])
admin_router = APIRouter(tags=["metrics"], dependencies=[Depends(require_admin), Depends(require_metric_governance)])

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


class ReferenceBody(BaseModel):
    certified_query_id: str = Field(min_length=1, max_length=256)
    reference_request: dict[str, Any]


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
    invalid_time_count: int | None = None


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
        raise HTTPException(status_code=403, detail=table_not_in_stack_message(denial, user, conn))


def _may_see_reference_values(user: Any, cert: dict[str, Any]) -> bool:
    return is_admin_session(user) or user.get("id") == cert["reference_owner_user_id"]


def _reveal_to(user: Any):
    from app.api.certified_queries import can_see_reference

    return lambda cert: cert is not None and can_see_reference(user, cert)


def _today():
    return datetime.now(UTC).date()


def _current_certification(certified_query_id: str) -> dict[str, Any]:
    repo = certified_queries_repo()
    query = repo.get(certified_query_id)
    cert = repo.newest_active_certifications([certified_query_id]).get(certified_query_id) if query else None
    if cert is None:
        raise _coded(409, "certification_required", "the certified query has no certification; certify it first")
    if not metric_reference.certification_is_current(query, cert):
        raise _coded(409, "certification_stale", "the certified query changed since it was certified; certify it again")
    return cert


def _reference_execution_failed(category: str | None, reveal: bool) -> HTTPException:
    extra = {"category": category or "other"} if reveal else {}
    return _coded(422, "reference_execution_failed", "the reference run failed", **extra)


def _invalid_time_values_error(count: int, reveal: bool) -> HTTPException:
    extra = {"invalid_count": count} if reveal else {}
    return _coded(
        422,
        "invalid_time_values",
        "the time column holds values that cannot be converted, so the metric cannot be verified",
        **extra,
    )


def _count_invalid_time_values(run: Any, contract: dict[str, Any], relation: str) -> int:
    sql = compile_invalid_time_check(contract, relation=relation)
    if sql is None:
        return 0
    return int(run(sql).rows[0][0])


def _run_for_caller(user: dict) -> Any:
    from app.api.certified_queries import EXECUTION_TIMEOUT_S
    from app.api.query import run_catalog_query

    return lambda sql: run_catalog_query(
        sql, user=user, max_rows=1, timeout_s=EXECUTION_TIMEOUT_S, shared_identity=False
    )


def _compare_to_reference(
    metric: dict[str, Any],
    contract: dict[str, Any],
    cert: dict[str, Any],
    normalized_request: dict[str, Any],
    reveal: bool,
) -> dict[str, Any]:
    from app.api.certified_queries import _run_as_owner

    owner = users_repo().get_by_id(cert["reference_owner_user_id"])
    if owner is None or owner.get("active") is False:
        raise _coded(409, "owner_unavailable", "the certified query's owner is not an active account")
    table = metric_table(metric)
    if table is None:
        raise _coded(422, "metric_table_unresolved", "the metric must reference exactly one registered table")
    type_findings = time_column_type_findings(contract, table)
    if type_findings:
        extra = {"column": contract["time_column"], "category": "type_mismatch"} if reveal else {}
        raise _coded(422, "time_column_not_temporal", type_findings[0].message, **extra)
    try:
        compiled = compile_metric_request(
            contract, metric_reference.compile_request(normalized_request), today=_today(), relation=table["name"]
        )
    except CompileError as e:
        raise _coded(422, "invalid_reference_request", e.message, reason=e.code) from None
    try:
        actual = _run_as_owner(owner, compiled.sql)
    except HTTPException as e:
        if isinstance(e.detail, dict) and e.detail.get("code") == "result_too_large":
            raise _coded(422, "result_too_large", "the reference run returned too many rows") from None
        raise _reference_execution_failed(getattr(e, "failure_category", None), reveal) from None
    except Exception as e:
        raise _reference_execution_failed(execution_failure_category(e), reveal) from None
    if contract.get("time_column_cast"):
        try:
            invalid = _count_invalid_time_values(lambda sql: _run_as_owner(owner, sql), contract, table["name"])
        except HTTPException as e:
            raise _reference_execution_failed(getattr(e, "failure_category", None), reveal) from None
        if invalid:
            raise _invalid_time_values_error(invalid, reveal)
    try:
        comparison = metric_reference.compare_scalar(cert["expected_result"], cert["tolerance"], actual)
    except metric_reference.ReferenceInvalid as e:
        raise _coded(422, e.code, e.message) from None
    except CertifiedQueryError as e:
        raise _coded(422, e.code, e.message, **e.extra) from None
    if not comparison.match:
        extra = {"diff": comparison.diff} if reveal else {}
        raise _coded(422, "reference_mismatch", "the metric does not match the certified query's result", **extra)
    return {"match": True, "certification_id": cert["id"]}


def _resolve_owner(reference: str) -> dict[str, Any]:
    users = users_repo()
    row = users.get_by_id(reference) or users.get_by_email_ci(reference)
    if row is None or row.get("active") is False:
        raise _coded(404, "owner_not_found", "no active user matches that email or id")
    return row


@admin_router.put(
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


@admin_router.delete(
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


def _invalid_time_count(user: dict, contract: dict[str, Any], relation: str) -> int | None:
    try:
        return _count_invalid_time_values(_run_for_caller(user), contract, relation)
    except Exception:
        return None


def _invalid_time_warning(count: int | None, contract: dict[str, Any]) -> str:
    if count is None:
        return (
            "the invalid-date check could not be run; verified numbers stay unverified if values cannot be converted."
        )
    if count:
        return (
            f"{count} row(s) hold time column values that cannot be converted to "
            f"{contract['time_column_cast']}; numbers computed over this metric are not verified while any remain."
        )
    return "every time column value converts cleanly."


class PreviewDraft(BaseModel):
    time_column: str = Field(default="", max_length=128)
    time_column_cast: Literal["DATE", "TIMESTAMP"] | None = None
    required_predicates: list[str] = Field(default_factory=list, max_length=20)
    dimensions: list[str] = Field(default_factory=list, max_length=50)
    grains: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("required_predicates")
    @classmethod
    def _predicate_length(cls, value: list[str]) -> list[str]:
        if any(len(item) > 2000 for item in value):
            raise ValueError("a predicate exceeds 2000 characters")
        return value


def _managed_metric(
    metric_id: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict[str, Any]:
    metric = _load_metric(metric_id)
    owner = metric_owners_repo().get(metric_id)
    _authorize(user, metric, owner, conn)
    return {"metric": metric, "owner": owner, "user": user}


def _build_preview(
    metric_id: str,
    time_column_cast: str | None,
    draft: PreviewDraft | None,
    managed: dict[str, Any],
) -> dict[str, Any]:
    metric = managed["metric"]
    owner = managed["owner"]
    user = managed["user"]
    table = metric_table(metric)
    prefilled = prefill_contract(metric, table["id"] if table else None, time_column_cast)
    if draft is not None:
        prefilled.update(
            time_column=draft.time_column,
            required_predicates=list(draft.required_predicates),
            dimensions=list(draft.dimensions),
            grains=list(draft.grains),
        )
    normalized, findings = eligibility_findings(metric, prefilled, _today())
    invalid_count = None
    warnings = [
        (
            "required_predicates are the ones in the draft being edited; compare them with canonical_sql."
            if draft is not None
            else "required_predicates were prefilled from the metric's filters and may be incomplete; "
            "compare them with canonical_sql, which can hold predicates the filters omit."
        ),
    ]
    if not prefilled["grains"]:
        warnings.append("grains is empty: no time breakdown is approved until grains are listed.")
    if normalized is not None and not findings and table is not None and time_column_cast:
        invalid_count = _invalid_time_count(user, normalized, table["name"])
        warnings.append(_invalid_time_warning(invalid_count, normalized))
    return {
        "metric_id": metric_id,
        "owner": {"user_id": owner["owner_user_id"], "email": owner.get("owner_email")} if owner else None,
        "contract": normalized or prefilled,
        "definition_hash": definition_hash(metric, normalized or prefilled),
        "metric_definition_hash": definition_hash(metric, None),
        "eligible": normalized is not None and not findings,
        "findings": [f.as_dict() for f in findings],
        "canonical_sql": metric.get("sql"),
        "warnings": warnings,
        "invalid_time_count": invalid_count,
    }


@router.get("/api/metric-approvals/{metric_id:path}/preview", response_model=ApprovalPreview)
def preview_metric_approval(
    metric_id: str,
    time_column_cast: str | None = Query(default=None, pattern="^(DATE|TIMESTAMP)$"),
    managed: dict[str, Any] = Depends(_managed_metric),
):
    """Prefill an approval contract from the metric row so the approver can review and edit it.

    ``definition_hash`` is the hash of the prefilled contract; ``metric_definition_hash``
    covers the metric row alone and is accepted as ``expected_definition_hash`` when the
    contract is edited before approving. Prefilled predicates come from the metric's
    ``filters`` and must be compared with ``canonical_sql`` before approving.
    """
    return _build_preview(metric_id, time_column_cast, None, managed)


@router.post("/api/metric-approvals/{metric_id:path}/preview", response_model=ApprovalPreview)
def preview_metric_approval_draft(
    metric_id: str,
    body: PreviewDraft,
    managed: dict[str, Any] = Depends(_managed_metric),
):
    """Validate the contract draft being edited (time column, conversion, predicates, dimensions, grains) against the metric.

    Same response as the GET preview, but the draft in the body replaces the
    metric row's values. Nothing is saved.
    """
    return _build_preview(metric_id, body.time_column_cast, body, managed)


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
    return approval_block(metric, _reveal_to(user))


@router.put("/api/metric-approvals/{metric_id:path}/reference", response_model=ApprovalBlock)
def set_metric_reference(
    metric_id: str,
    body: ReferenceBody,
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Couple the metric to a certified query's result (owner or admin).

    The metric's current approved contract is run with `reference_request` as the
    certification's reference owner and its `value` is compared with the certified
    expected result (exactly one row with a `value` column) under the certification's
    tolerance. A mismatch answers 422 `reference_mismatch` with a diff, a failed run
    422 `reference_execution_failed`. Later approvals of the metric repeat the check.
    """
    from app.api.certified_queries import _load_visible, _Reach

    links = metric_reference_links_repo()
    metric = _load_metric(metric_id)
    owner = metric_owners_repo().get(metric_id)
    _authorize(user, metric, owner, conn)
    query = _load_visible(body.certified_query_id, _Reach(user, conn))
    block = approval_block(metric)
    if block["state"] != "approved":
        raise _coded(409, "approval_required", "approve the metric before coupling it to a certified query")
    try:
        normalized_request = metric_reference.normalize_reference_request(body.reference_request)
    except metric_reference.ReferenceInvalid as e:
        raise _coded(422, e.code, e.message) from None
    cert = _current_certification(query["id"])
    if not _may_see_reference_values(user, cert):
        raise _coded(
            403,
            "reference_owner_required",
            "only the certification's reference owner or an admin can couple a metric to this query",
        )
    comparison = _compare_to_reference(metric, block["contract"], cert, normalized_request, reveal=True)
    previous = links.get(metric_id)
    digest = metric_reference.request_hash(normalized_request)
    try:
        links.set(
            metric_id=metric_id,
            certified_query_id=query["id"],
            certification_id=cert["id"],
            reference_request=normalized_request,
            reference_request_hash=digest,
            comparison=comparison,
            set_by=user["id"],
            approval_id=block["approval_id"],
            approval_definition_hash=block["definition_hash"],
        )
    except ReferenceNotCurrent:
        raise _coded(409, "reference_changed", "the certified query changed while it was being checked") from None
    log_safe(
        user_id=user.get("id"),
        action="metric.reference_set",
        resource=f"metric:{metric_id}"[:256],
        params={
            "certified_query_id": query["id"],
            "certification_id": cert["id"],
            "reference_request_hash": digest,
            "previous_certified_query_id": previous["certified_query_id"] if previous else None,
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return approval_block(metric_repo().get(metric_id) or metric, _reveal_to(user))


@router.delete("/api/metric-approvals/{metric_id:path}/reference", status_code=204)
def clear_metric_reference(
    metric_id: str,
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Remove the metric's coupling to a certified query (owner or admin). Existing approvals are kept."""
    links = metric_reference_links_repo()
    metric = _load_metric(metric_id)
    owner = metric_owners_repo().get(metric_id)
    _authorize(user, metric, owner, conn)
    previous = links.get(metric_id)
    if previous is None or not links.delete(metric_id):
        raise _coded(404, "reference_not_set", "the metric is not coupled to a certified query")
    log_safe(
        user_id=user.get("id"),
        action="metric.reference_clear",
        resource=f"metric:{metric_id}"[:256],
        params={"previous_certified_query_id": previous["certified_query_id"]},
        result="success",
        client_kind=client_kind_from_user(user),
    )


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
    link = metric_reference_links_repo().get(metric_id)
    fence = None
    if link is not None:
        cert = _current_certification(link["certified_query_id"])
        if not _may_see_reference_values(user, cert):
            raise _coded(
                403,
                "reference_owner_required",
                "only the certification's reference owner or an admin can approve a metric coupled to this query",
            )
        _compare_to_reference(metric, normalized, cert, link["reference_request"], reveal=True)
        fence = {
            "certified_query_id": link["certified_query_id"],
            "certification_id": cert["id"],
            "request_hash": link["reference_request_hash"],
        }
    try:
        approval = approvals.create(
            metric_id=metric_id,
            definition_hash=current_hash,
            definition=definition_snapshot(metric, normalized),
            contract=normalized,
            owner_user_id=owner["owner_user_id"],
            approved_by=user["id"],
            admin_override=admin_override,
            max_age_s=body.max_age_s,
            reference=fence,
        )
    except ReferenceNotCurrent:
        raise _coded(
            409, "reference_changed", "the metric's certified query changed while it was being checked"
        ) from None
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
            "reference_certification_id": fence["certification_id"] if fence else None,
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return approval_block(metric_repo().get(metric_id) or metric, _reveal_to(user))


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
    return approval_block(metric, _reveal_to(user))
