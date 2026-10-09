from __future__ import annotations

from datetime import datetime
from typing import Any

from src.repositories import RequiresPostgresBackend, metric_approvals_repo, metric_owners_repo, table_registry_repo
from src.semantic.metric_compiler import CompileError, compile_metric_request
from src.semantic.metric_contract import (
    ALLOWED_GRAINS,
    ContractInvalid,
    Finding,
    definition_hash,
    normalize_contract,
)

STATE_APPROVED = "approved"
STATE_LAPSED = "lapsed"
STATE_NONE = "none"
STATE_UNAVAILABLE = "unavailable"


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _owner_view(owner: dict[str, Any] | None) -> dict[str, Any] | None:
    if not owner:
        return None
    return {"user_id": owner["owner_user_id"], "email": owner.get("owner_email")}


def evaluate_approval(
    metric: dict[str, Any], active_rows: list[dict[str, Any]], owner: dict[str, Any] | None
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "state": STATE_NONE,
        "approval_id": None,
        "definition_hash": None,
        "owner": _owner_view(owner),
        "approved_by": None,
        "approved_at": None,
        "admin_override": None,
        "max_age_s": None,
        "contract": None,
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
            "approved_at": _iso(chosen["approved_at"]),
            "admin_override": chosen["admin_override"],
            "max_age_s": chosen["max_age_s"],
            "contract": chosen["contract"],
        }
    )
    return block


def approval_block(metric: dict[str, Any]) -> dict[str, Any]:
    try:
        owner = metric_owners_repo().get(metric["id"])
        rows = metric_approvals_repo().list_active(metric["id"])
    except RequiresPostgresBackend:
        return {"state": STATE_UNAVAILABLE, "reason": "requires_postgres_backend"}
    return evaluate_approval(metric, rows, owner)


def metric_table(metric: dict[str, Any]) -> dict[str, Any] | None:
    names = list(dict.fromkeys(metric.get("tables") or ([metric["table_name"]] if metric.get("table_name") else [])))
    if len(names) != 1:
        return None
    return table_registry_repo().get_by_name(names[0])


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


def table_findings(metric: dict[str, Any], normalized: dict[str, Any], today: Any) -> list[Finding]:
    table = metric_table(metric)
    if table is None:
        return [Finding("table", "metric_table_unresolved", "the metric must reference exactly one registered table")]
    if normalized["table"] != table["id"]:
        return [Finding("table", "table_mismatch", f"contract table must be the metric's table '{table['id']}'")]
    return probe_contract(normalized, table["name"], today)


def eligibility_findings(
    metric: dict[str, Any], contract: Any, today: Any
) -> tuple[dict[str, Any] | None, list[Finding]]:
    try:
        normalized = normalize_contract(contract)
    except ContractInvalid as e:
        return None, e.findings
    return normalized, table_findings(metric, normalized, today)
