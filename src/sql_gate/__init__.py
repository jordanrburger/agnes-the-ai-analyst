from __future__ import annotations

from src.sql_gate.authorize import GatePrincipal, authorize, check_sql
from src.sql_gate.catalog_view import CatalogSnapshotUnavailable, CatalogView, ResolvedRelation, resolve
from src.sql_gate.parse import FunctionRef, ParsedSql, Refusal, RelationRef, parse_sql

_CATALOG_UNAVAILABLE_HINT = (
    "Agnes could not verify which data sources this query may reference; retry the query."
)
_STRING_DETAIL_CODES = frozenset({"sql_reference_not_allowed", "sql_catalog_metadata"})
_SUBJECT_KEYS = {
    "sql_function_not_allowed": "function",
    "sql_file_reference": "path",
    "sql_reference_not_found": "table",
}


def catalog_unavailable_refusal() -> Refusal:
    return Refusal("catalog_gate_unavailable", 503, _CATALOG_UNAVAILABLE_HINT)


def refusal_to_http(refusal: Refusal):
    from fastapi import HTTPException

    if refusal.code == "catalog_gate_unavailable":
        return HTTPException(
            status_code=503,
            detail={"reason": "catalog_gate_unavailable", "hint": _CATALOG_UNAVAILABLE_HINT},
        )
    if refusal.code in _STRING_DETAIL_CODES:
        return HTTPException(status_code=refusal.status, detail=refusal.message)
    if refusal.code.startswith(("sf_path_", "kbc_path_", "bq_path_", "dbx_path_")):
        return HTTPException(status_code=refusal.status, detail=refusal.subject_detail)
    detail = {"error": refusal.code, "message": refusal.message}
    key = _SUBJECT_KEYS.get(refusal.code)
    if key and refusal.subject:
        detail[key] = refusal.subject
    return HTTPException(status_code=refusal.status, detail=detail)


__all__ = [
    "CatalogSnapshotUnavailable",
    "CatalogView",
    "FunctionRef",
    "GatePrincipal",
    "ParsedSql",
    "Refusal",
    "RelationRef",
    "ResolvedRelation",
    "authorize",
    "catalog_unavailable_refusal",
    "check_sql",
    "parse_sql",
    "refusal_to_http",
    "resolve",
]
