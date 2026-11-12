from __future__ import annotations

from datetime import datetime
from typing import Any

import duckdb
import sqlglot
from sqlglot import exp

from src.repositories import (
    RequiresPostgresBackend,
    metric_approvals_repo,
    metric_execution_policies_repo,
    metric_owners_repo,
    profile_repo,
    table_registry_repo,
    users_repo,
)
from src.semantic.metric_compiler import CompileError, compile_metric_request
from src.semantic.metric_contract import (
    ALLOWED_GRAINS,
    ContractInvalid,
    Finding,
    canonical_aggregate,
    definition_hash,
    normalize_contract,
)
from src.semantic.metric_reference import reference_block

STATE_APPROVED = "approved"
STATE_LAPSED = "lapsed"
STATE_NONE = "none"
STATE_UNAVAILABLE = "unavailable"


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _owner_view(owner: dict[str, Any] | None) -> dict[str, Any] | None:
    if not owner:
        return None
    return {"user_id": owner["owner_user_id"], "email": owner.get("owner_email"), "name": owner.get("owner_name")}


def approver_emails(rows: list[dict[str, Any]]) -> dict[str, str | None]:
    return users_repo().get_by_ids(sorted({row["approved_by"] for row in rows if row.get("approved_by")}))


def evaluate_approval(
    metric: dict[str, Any],
    active_rows: list[dict[str, Any]],
    owner: dict[str, Any] | None,
    emails: dict[str, str | None] | None = None,
    refresh_on_open: bool = False,
    filterable_dimensions: list[str] | None = None,
    reader_time_range: bool = False,
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "state": STATE_NONE,
        "approval_id": None,
        "definition_hash": None,
        "owner": _owner_view(owner),
        "approved_by": None,
        "approved_by_email": None,
        "approved_at": None,
        "admin_override": None,
        "max_age_s": None,
        "contract": None,
        "scope": "contract",
        "refresh_on_open": refresh_on_open,
        "filterable_dimensions": list(filterable_dimensions or []),
        "reader_time_range": reader_time_range,
    }
    if not active_rows:
        return block
    matching = next(
        (row for row in active_rows if definition_hash(metric, row["contract"]) == row["definition_hash"]),
        None,
    )
    chosen = matching or active_rows[0]
    block.update(
        {
            "state": STATE_APPROVED if matching else STATE_LAPSED,
            "approval_id": chosen["id"],
            "definition_hash": chosen["definition_hash"],
            "approved_by": chosen["approved_by"],
            "approved_by_email": (emails or {}).get(chosen["approved_by"]),
            "approved_at": _iso(chosen["approved_at"]),
            "admin_override": chosen["admin_override"],
            "max_age_s": chosen["max_age_s"],
            "contract": chosen["contract"],
        }
    )
    return block


def approval_block(metric: dict[str, Any], reveal_reference: Any = None) -> dict[str, Any]:
    try:
        owner = metric_owners_repo().get(metric["id"])
        rows = metric_approvals_repo().list_active(metric["id"])
        policy = metric_execution_policies_repo().get(metric["id"])
    except RequiresPostgresBackend:
        return {"state": STATE_UNAVAILABLE, "reason": "requires_postgres_backend"}
    block = evaluate_approval(metric, rows, owner, approver_emails(rows), **policy_fields(policy))
    try:
        block["reference"] = reference_block(metric["id"], reveal_reference)
    except RequiresPostgresBackend:
        block["reference"] = None
    return block


def policy_fields(policy: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "refresh_on_open": bool(policy and policy["refresh_on_open"]),
        "filterable_dimensions": list((policy or {}).get("filterable_dimensions") or []),
        "reader_time_range": bool(policy and policy["reader_time_range"]),
    }


def metric_table(metric: dict[str, Any]) -> dict[str, Any] | None:
    names = list(dict.fromkeys(metric.get("tables") or ([metric["table_name"]] if metric.get("table_name") else [])))
    if len(names) != 1:
        return None
    repo = table_registry_repo()
    rows = repo.list_all()
    by_name = [row for row in rows if row["name"] == names[0]]
    if len(by_name) == 1:
        return by_name[0]
    if by_name:
        return None
    return repo.get(names[0])


def probe_contract(contract: dict[str, Any], relation: str, today: Any) -> list[Finding]:
    requests: list[dict[str, Any]] = [{"time_range": {"last_days": 1}}]
    requests.append(
        {
            "dimensions": list(contract["dimensions"]),
            "time_range": {"last_days": 1},
            "grain": contract["grains"][0] if contract["grains"] else None,
        }
    )
    for grain in contract["grains"]:
        if grain in ALLOWED_GRAINS:
            requests.append({"time_range": {"last_days": 1}, "grain": grain})
    findings: list[Finding] = []
    for request in requests:
        try:
            compile_metric_request(contract, request, today=today, relation=relation)
        except CompileError as e:
            findings.append(Finding("contract", e.code, e.message))
            break
    return findings


def aggregate_findings(metric: dict[str, Any], normalized: dict[str, Any]) -> list[Finding]:
    expression = metric.get("expression")
    if not expression:
        return []
    try:
        canonical = canonical_aggregate(expression, "aggregate")
    except ContractInvalid:
        return [Finding("aggregate", "metric_expression_unsupported", "the metric's own expression is not approvable")]
    if canonical != normalized["aggregate"]:
        return [
            Finding(
                "aggregate",
                "aggregate_mismatch",
                f"contract aggregate must equal the metric's expression: {canonical}",
            )
        ]
    return []


def table_findings(metric: dict[str, Any], normalized: dict[str, Any], today: Any) -> list[Finding]:
    table = metric_table(metric)
    if table is None:
        return [Finding("table", "metric_table_unresolved", "the metric must reference exactly one registered table")]
    if normalized["table"] != table["id"]:
        return [Finding("table", "table_mismatch", f"contract table must be the metric's table '{table['id']}'")]
    aggregate_finding = aggregate_findings(metric, normalized)
    if aggregate_finding:
        return aggregate_finding
    column_findings = column_existence_findings(normalized, table["id"], table["name"])
    if column_findings:
        return column_findings
    type_findings = time_column_type_findings(normalized, table)
    if type_findings:
        return type_findings
    return probe_contract(normalized, table["name"], today)


def referenced_columns(contract: dict[str, Any]) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = [("time_column", contract["time_column"])]
    found.extend((f"dimensions[{i}]", name) for i, name in enumerate(contract["dimensions"]))
    expressions = [("aggregate", contract["aggregate"])]
    expressions.extend((f"required_predicates[{i}]", p) for i, p in enumerate(contract["required_predicates"]))
    for path, text in expressions:
        for column in sqlglot.parse_one(text, read="duckdb").find_all(exp.Column):
            found.append((path, column.name))
    return found


def table_column_names(table_id: str, table_name: str) -> set[str]:
    profiles = profile_repo()
    profile = profiles.get(table_name) or profiles.get(table_id) or {}
    return {str(c["name"]).lower() for c in profile.get("columns") or [] if c.get("name")}


def table_column_types(table: dict[str, Any]) -> dict[str, str] | None:
    from app.utils import LOCAL_PARQUET_READ_EXPR, resolve_local_parquet_glob
    from src.db import _open_duckdb

    if str(table.get("query_mode") or "").lower() == "remote":
        return None
    parquet = resolve_local_parquet_glob(table["id"], table.get("source_type"), registry_name=table.get("name"))
    if parquet is None:
        return None
    connection = _open_duckdb(":memory:")
    try:
        described = connection.execute(f"DESCRIBE SELECT * FROM {LOCAL_PARQUET_READ_EXPR}", [parquet]).fetchall()
    except duckdb.Error:
        return None
    finally:
        connection.close()
    return {str(row[0]).lower(): str(row[1]).upper() for row in described}


def is_temporal_type(column_type: str) -> bool:
    return column_type == "DATE" or column_type.startswith("TIMESTAMP")


def time_column_type_findings(contract: dict[str, Any], table: dict[str, Any]) -> list[Finding]:
    types = table_column_types(table)
    column_type = (types or {}).get(contract["time_column"].lower())
    if column_type is None or is_temporal_type(column_type):
        return []
    if contract.get("time_column_cast") and column_type == "VARCHAR":
        return []
    hint = (
        "set time_column_cast to DATE or TIMESTAMP to convert text"
        if column_type == "VARCHAR"
        else "the time column must be a DATE or TIMESTAMP column"
    )
    return [
        Finding(
            "time_column",
            "time_column_not_temporal",
            f"time column '{contract['time_column']}' has type {column_type}; {hint}",
        )
    ]


def column_existence_findings(contract: dict[str, Any], table_id: str, table_name: str) -> list[Finding]:
    known = table_column_names(table_id, table_name)
    if not known:
        return [
            Finding(
                "table",
                "columns_unknown",
                f"column metadata for table '{table_id}' is not available yet; refresh the table's profile and try again",
            )
        ]
    return [
        Finding(path, "unknown_column", f"column '{name}' does not exist on table '{table_id}'")
        for path, name in referenced_columns(contract)
        if name.lower() not in known
    ]


def eligibility_findings(
    metric: dict[str, Any], contract: Any, today: Any
) -> tuple[dict[str, Any] | None, list[Finding]]:
    try:
        normalized = normalize_contract(contract)
    except ContractInvalid as e:
        return None, e.findings
    return normalized, table_findings(metric, normalized, today)
