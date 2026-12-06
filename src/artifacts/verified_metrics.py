from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from src.artifacts import certified_entries, provenance
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import MetricRefused, Query
from src.semantic.metric_compiler import (
    CompiledQuery,
    CompileError,
    compile_invalid_time_check,
    compile_metric_request,
)
from src.semantic.metric_contract import COMPILER_VERSION, definition_hash

APPROVAL_REVOKED = "approval_revoked"
DEFINITION_CHANGED = "definition_changed"
DATA_TOO_OLD = "data_too_old"

FEATURE_DISABLED = "feature_disabled"
SQL_ENTRY = "sql_entry"
ROW_CAP_EXCEEDED = "row_cap_exceeded"
INVALID_TIME_VALUES = "invalid_time_values"
INVALID_TIME_CHECK_FAILED = "invalid_time_check_failed"

WITHHOLDING_LAPSES = frozenset({APPROVAL_REVOKED, DEFINITION_CHANGED}) | certified_entries.WITHHOLDING_LAPSES


@dataclass(frozen=True)
class Resolution:
    lapse: str | None = None
    approval: dict[str, Any] | None = None
    metric: dict[str, Any] | None = None
    compiled: CompiledQuery | None = None
    approver_email: str | None = None
    relation: str | None = None
    remote: bool = False

    @property
    def sql(self) -> str | None:
        return self.compiled.sql if self.compiled is not None else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def pin_entry(query: Query) -> tuple[Query, str]:
    from app.instance_config import get_metric_governance_enabled
    from src.repositories import metric_repo, table_registry_repo
    from src.semantic.metric_approval import STATE_APPROVED, STATE_UNAVAILABLE, approval_block

    if not get_metric_governance_enabled():
        raise ArtifactError(
            "feature_disabled",
            422,
            "verified numbers from metrics are turned off on this instance",
        )
    metric_id = query.metric_id
    metric = metric_repo().get(metric_id)
    if metric is None:
        raise MetricRefused(f"metric {metric_id!r} does not exist")
    block = approval_block(metric)
    if block["state"] == STATE_UNAVAILABLE:
        raise ArtifactError(
            "metric_approval_unavailable",
            501,
            "verified metrics need the Postgres app-state backend",
        )
    if block["state"] != STATE_APPROVED:
        raise ArtifactError(
            "metric_not_approved",
            422,
            f"metric {metric_id!r} has no current approval",
            hint="ask the metric's owner or an admin to approve it in the metric catalog, then publish again",
        )
    contract = block["contract"]
    table = table_registry_repo().get(contract["table"])
    if table is None:
        raise MetricRefused(f"the table of metric {metric_id!r} is not registered")
    unknown = sorted(set(query.reader_filters) - set(contract["dimensions"]))
    if unknown:
        raise MetricRefused(f"reader_filters name dimensions the approval does not cover: {', '.join(unknown)}")
    try:
        compiled = compile_metric_request(
            contract, query.request, today=datetime.now(UTC).date(), relation=table["name"]
        )
    except CompileError as exc:
        raise MetricRefused(exc.message) from exc
    pin = {
        "approval_id": block["approval_id"],
        "definition_hash": block["definition_hash"],
        "table": contract["table"],
    }
    return replace(query, pin=pin), compiled.sql


def load_pinned(query: Query, conn: Any = None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    from src.repositories import metric_approvals_repo, metric_repo

    approvals = metric_approvals_repo()
    metric_id = query.metric_id
    approval_id = str((query.pin or {}).get("approval_id") or "")
    if conn is not None:
        return approvals.get_in(conn, approval_id), approvals.metric_in(conn, metric_id)
    from src.request_memo import memoized

    approval = memoized(
        ("metric_approval", approval_id), lambda: approvals.get(approval_id), tables=("metric_approvals",)
    )
    metric = memoized(
        ("metric_definition", metric_id), lambda: metric_repo().get(metric_id), tables=("metric_definitions",)
    )
    return approval, metric


def load_current(query: Query) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    from src.repositories import metric_approvals_repo, metric_repo

    approval_id = str((query.pin or {}).get("approval_id") or "")
    return metric_approvals_repo().get(approval_id), metric_repo().get(query.metric_id)


def lapse_reason(query: Query, approval: dict[str, Any] | None, metric: dict[str, Any] | None) -> str | None:
    if approval is None or approval.get("revoked_at") is not None or metric is None:
        return APPROVAL_REVOKED
    pin = query.pin or {}
    if approval["metric_id"] != query.metric_id or approval["definition_hash"] != pin.get("definition_hash"):
        return DEFINITION_CHANGED
    if definition_hash(metric, approval["contract"]) != approval["definition_hash"]:
        return DEFINITION_CHANGED
    return None


def resolve_for_run(query: Query, now: datetime, empty_filter_keys: tuple[str, ...] = ()) -> Resolution:
    from src.repositories import table_registry_repo
    from src.semantic.metric_approval import approver_emails

    approval, metric = load_pinned(query)
    reason = lapse_reason(query, approval, metric)
    if reason is not None:
        return Resolution(lapse=reason)
    assert approval is not None
    contract = approval["contract"]
    table = table_registry_repo().get(contract["table"])
    if table is None:
        return Resolution(lapse=DEFINITION_CHANGED)
    compiled = compile_metric_request(
        contract, query.request, today=now.date(), relation=table["name"], empty_filter_keys=empty_filter_keys
    )
    emails = approver_emails([approval])
    return Resolution(
        approval=approval,
        metric=metric,
        compiled=compiled,
        approver_email=emails.get(approval["approved_by"]),
        relation=table["name"],
        remote=str(table.get("query_mode") or "").lower() == "remote",
    )


def invalid_time_value_count(resolution: Resolution, run: Callable[[str], Any]) -> int | None:
    assert resolution.approval is not None and resolution.relation is not None and resolution.compiled is not None
    if resolution.remote:
        return 0
    sql = compile_invalid_time_check(
        resolution.approval["contract"],
        relation=resolution.relation,
        filters=resolution.compiled.params_echo.get("filters"),
    )
    if sql is None:
        return 0
    try:
        return int(run(sql).rows[0][0])
    except Exception:
        return None


def build_evidence(
    resolution: Resolution, dependencies: list[dict[str, Any]], now: datetime, invalid_time_count: int | None = 0
) -> dict[str, Any]:
    assert resolution.approval is not None and resolution.compiled is not None and resolution.metric is not None
    data_as_of, unverified = provenance.summarize(dependencies)
    if invalid_time_count is None:
        unverified = INVALID_TIME_CHECK_FAILED
    elif invalid_time_count > 0:
        unverified = INVALID_TIME_VALUES
    expires_at = None
    if data_as_of is not None:
        expires_at = datetime.fromisoformat(data_as_of) + timedelta(seconds=int(resolution.approval["max_age_s"]))
    metric = resolution.metric
    params = resolution.compiled.params_echo
    return {
        "kind": "metric",
        "metric_id": metric["id"],
        "metric_name": metric.get("display_name") or metric.get("name") or metric["id"],
        "approval_id": resolution.approval["id"],
        "definition_hash": resolution.approval["definition_hash"],
        "approved_by_email": resolution.approver_email,
        "compiled_sql": resolution.compiled.sql,
        "params_echo": params,
        "resolved": params.get("time_range"),
        "compiler_version": COMPILER_VERSION,
        "dependencies": dependencies,
        "data_as_of": data_as_of,
        "expires_at": _iso(expires_at),
        "unverified": unverified,
        "invalid_time_count": invalid_time_count,
        "computed_at": now.isoformat(),
    }


def lapsed_evidence(query: Query, reason: str) -> dict[str, Any]:
    return {
        "kind": "metric",
        "metric_id": query.metric_id,
        "approval_id": (query.pin or {}).get("approval_id"),
        "lapsed": reason,
    }


def _projection(
    query: Query | None,
    status: str,
    reason: str | None,
    now: datetime,
    evidence: dict[str, Any] | None = None,
    result_id: str | None = None,
) -> dict[str, Any]:
    is_metric = query is not None and query.metric is not None
    evidence = evidence or {}
    return {
        "status": status,
        "reason": reason,
        "kind": "metric" if is_metric else "sql",
        "metric_id": query.metric_id if query is not None and is_metric else None,
        "metric_name": evidence.get("metric_name"),
        "approved_by_email": evidence.get("approved_by_email"),
        "certified_query_slug": None,
        "certified_query_title": None,
        "certified_by_email": None,
        "check_health": None,
        "last_check_at": None,
        "missing_columns": None,
        "data_as_of": evidence.get("data_as_of"),
        "expires_at": evidence.get("expires_at"),
        "checked_at": now.isoformat(),
        "result_id": result_id,
    }


def evaluate(
    query: Query | None,
    *,
    mode: str,
    row: dict[str, Any] | None,
    has_object: bool,
    now: datetime,
    loaded: tuple[dict[str, Any] | None, dict[str, Any] | None] | None = None,
    transient: bool = False,
) -> dict[str, Any]:
    verification = _evaluate(
        query, mode=mode, row=row, has_object=has_object, now=now, loaded=loaded, transient=transient
    )
    verification["data_mode"] = mode
    return verification


def _evaluate(
    query: Query | None,
    *,
    mode: str,
    row: dict[str, Any] | None,
    has_object: bool,
    now: datetime,
    loaded: tuple[dict[str, Any] | None, dict[str, Any] | None] | None = None,
    transient: bool = False,
) -> dict[str, Any]:
    if query is not None and query.certified is not None:
        return certified_entries.evaluate(
            query, row=row, has_object=has_object, now=now, mode=mode, transient=transient
        )
    if query is None or query.metric is None:
        return _projection(query, "unverified", SQL_ENTRY, now)
    row = row or {}
    if row.get("truncated"):
        return _projection(query, "unverified", ROW_CAP_EXCEEDED, now)
    evidence = row.get("evidence")
    if not isinstance(evidence, dict) or evidence.get("kind") != "metric":
        return _projection(query, "unverified", provenance.PROVENANCE_UNKNOWN, now)
    result_id = row.get("result_id")
    if evidence.get("lapsed"):
        return _projection(query, "lapsed", str(evidence["lapsed"]), now, evidence)
    approval, metric = loaded if loaded is not None else load_pinned(query)
    reason = lapse_reason(query, approval, metric)
    if reason is not None:
        return _projection(query, "lapsed", reason, now, evidence, result_id)
    from app.instance_config import get_metric_governance_enabled

    if not get_metric_governance_enabled():
        return _projection(query, "unverified", FEATURE_DISABLED, now, evidence, result_id)
    if not has_object or not (result_id or transient):
        return _projection(query, "unverified", provenance.PROVENANCE_UNKNOWN, now, evidence)
    if evidence.get("unverified"):
        return _projection(query, "unverified", str(evidence["unverified"]), now, evidence, result_id)
    expires = evidence.get("expires_at")
    if not expires:
        return _projection(query, "unverified", provenance.PROVENANCE_UNKNOWN, now, evidence, result_id)
    if datetime.fromisoformat(expires) <= now:
        return _projection(query, "lapsed", DATA_TOO_OLD, now, evidence, result_id)
    standing = provenance.scope_status(evidence)
    if standing is None:
        return _projection(query, "unverified", provenance.SCOPE_UNKNOWN, now, evidence, result_id)
    return _projection(query, standing, None, now, evidence, result_id)


def unavailable(query: Query | None, now: datetime) -> dict[str, Any]:
    return labelled(query, "unverified", provenance.PROVENANCE_UNKNOWN, now)


def labelled(query: Query | None, status: str, reason: str | None, now: datetime) -> dict[str, Any]:
    if query is not None and query.certified is not None:
        return certified_entries.projection(query, status, reason, now)
    return _projection(query, status, reason, now)


def withholds_rows(verification: dict[str, Any]) -> bool:
    return verification["status"] == "lapsed" and verification["reason"] in WITHHOLDING_LAPSES


def detail(evidence: dict[str, Any] | None) -> dict[str, Any] | None:
    if isinstance(evidence, dict) and evidence.get("kind") == certified_entries.KIND:
        return certified_entries.detail(evidence)
    if not isinstance(evidence, dict) or evidence.get("kind") != "metric" or evidence.get("lapsed"):
        return None
    return {
        "approval_id": evidence.get("approval_id"),
        "definition_hash": evidence.get("definition_hash"),
        "compiled_sql": evidence.get("compiled_sql"),
        "params_echo": evidence.get("params_echo"),
        "resolved": evidence.get("resolved"),
        "compiler_version": evidence.get("compiler_version"),
        "dependencies": evidence.get("dependencies") or [],
    }
