from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from src.sql_gate.catalog_view import CatalogView, ResolvedRelation, resolve
from src.sql_gate.functions import DENIED, function_allowed
from src.sql_gate.parse import ParsedSql, Refusal, parse_sql
from src.sql_safe import SQL_INTROSPECTION_RE

_EXTRACT_CATALOG_MESSAGE = (
    "query references an un-granted source catalog directly; use the granted table name (unqualified) instead"
)
INTERNAL_EXTRACT_TABLES = ("_meta", "_remote_attach", "_remote_links")
INTERNAL_EXTRACT_TABLE_MESSAGE = (
    "query references an internal extract metadata table (_meta/_remote_attach/_remote_links)"
)
CATALOG_UNAVAILABLE_HINT = "Agnes could not verify which data sources this query may reference; retry the query."
_FILE_MESSAGE = "Files and paths cannot be read in a query. Register the data as a table and query it by name."
_FUNCTION_MESSAGE = (
    "The function {name!r} is not allowed in a query. Functions that read files, list directories, inspect "
    "the engine, change settings or run SQL given as a string are refused; query registered views by name."
)
_FUNCTION_UNKNOWN_LOCALLY_MESSAGE = (
    "The function {name!r} is not available here: this statement reads no registered table, so it runs on "
    "the server's local engine, which has no such function. A remote source's own functions (BigQuery, "
    "Snowflake, Databricks) are available only in a statement that reads one of that source's registered "
    "tables; query registered views by name."
)
_FUNCTION_NOT_IN_DUCKDB_MESSAGE = (
    "The function {name!r} does not exist here: this statement runs on DuckDB, which has no such function. "
    "Functions from other SQL dialects (Snowflake, BigQuery, Databricks) are not available; rewrite it in DuckDB SQL."
)


@dataclass(frozen=True)
class GatePrincipal:
    is_admin: bool
    readable_views: frozenset[str]
    internal_readable: Callable[[str], bool]
    source_path_refusal: Callable[[str, str, str], Refusal | None]
    not_in_stack_message: Callable[[str, str], str] | None = None
    not_ready_message: Callable[[str], str | None] | None = None


def catalog_unavailable_refusal() -> Refusal:
    return Refusal("catalog_gate_unavailable", 503, CATALOG_UNAVAILABLE_HINT)


def _metadata_refusal() -> Refusal:
    from app.api.query import _CATALOG_METADATA_MESSAGE

    return Refusal("sql_catalog_metadata", 400, _CATALOG_METADATA_MESSAGE)


def _not_ready(name: str, principal: GatePrincipal) -> Refusal | None:
    if principal.not_ready_message is None:
        return None
    message = principal.not_ready_message(name)
    return Refusal("sql_table_not_ready", 400, message, subject=name) if message else None


def _not_in_stack(name: str, principal: GatePrincipal, lookup: str | None = None) -> Refusal:
    from src.query_error_hints import source_system_path_hint
    from src.rbac import table_not_in_stack_message

    not_ready = _not_ready(lookup or name, principal)
    if not_ready is not None:
        return not_ready
    if principal.not_in_stack_message is not None:
        message = principal.not_in_stack_message(name, lookup or name)
    else:
        message = table_not_in_stack_message(name)
    hint = source_system_path_hint(name)
    return Refusal("sql_reference_not_allowed", 403, f"{message} {hint}" if hint else message, subject=name)


def _unknown_relation(written: str, principal: GatePrincipal) -> Refusal:
    from src.query_error_hints import unregistered_table_name_hint

    if not principal.is_admin:
        return _not_in_stack(written, principal)
    not_ready = _not_ready(written, principal)
    if not_ready is not None:
        return not_ready
    return Refusal(
        "sql_reference_not_found",
        400,
        f"{written!r} does not exist on this instance. {unregistered_table_name_hint(written)}",
        subject=written,
    )


def _relation_refusal(relation: ResolvedRelation, principal: GatePrincipal) -> Refusal | None:
    from connectors.internal.access import is_internal_table

    place = relation.place
    if place == "input":
        return None
    if not principal.is_admin and relation.name in INTERNAL_EXTRACT_TABLES:
        return Refusal("sql_reference_not_allowed", 403, INTERNAL_EXTRACT_TABLE_MESSAGE, subject=relation.ref.written)
    if place == "system":
        return _metadata_refusal()
    if place == "file":
        return Refusal("sql_file_reference", 400, _FILE_MESSAGE, subject=relation.ref.written)
    if place == "unknown":
        return _unknown_relation(relation.ref.written, principal)
    if place == "remote":
        return principal.source_path_refusal(relation.catalog, relation.schema, relation.name)
    if principal.is_admin:
        return None
    if place == "extract":
        return Refusal("sql_reference_not_allowed", 403, _EXTRACT_CATALOG_MESSAGE, subject=relation.ref.written)
    if relation.schema == "main" and is_internal_table(relation.name):
        return None if principal.internal_readable(relation.name) else _not_in_stack(relation.name, principal)
    if relation.schema == "main" and relation.name in principal.readable_views:
        return None
    return _not_in_stack(relation.ref.written, principal, relation.name if relation.schema == "main" else None)


def authorize(parsed: ParsedSql, resolved: Sequence[ResolvedRelation], principal: GatePrincipal) -> Refusal | None:
    if parsed.catalog_listing:
        return _metadata_refusal()
    for relation in resolved:
        refusal = _relation_refusal(relation, principal)
        if refusal is not None:
            return refusal
    for function in parsed.functions:
        if not function_allowed(function.name, function.kind):
            if SQL_INTROSPECTION_RE.fullmatch(function.name.lower()):
                return _metadata_refusal()
            if function.kind == "scalar" and function.name.lower() not in DENIED:
                message = _FUNCTION_NOT_IN_DUCKDB_MESSAGE if resolved else _FUNCTION_UNKNOWN_LOCALLY_MESSAGE
                return Refusal(
                    "sql_function_not_allowed",
                    400,
                    message.format(name=function.name),
                    subject=function.name,
                )
            return Refusal(
                "sql_function_not_allowed", 400, _FUNCTION_MESSAGE.format(name=function.name), subject=function.name
            )
    return None


def check_sql(sql: str, *, view: CatalogView, principal: GatePrincipal) -> ParsedSql | Refusal:
    from src.sql_gate.parse import _UNINSPECTABLE_MESSAGE
    from src.sql_length import max_inspected_sql_bytes

    try:
        parsed = parse_sql(sql, max_bytes=max_inspected_sql_bytes())
    except Exception:
        return Refusal("sql_not_inspectable", 400, _UNINSPECTABLE_MESSAGE)
    if isinstance(parsed, Refusal):
        return parsed
    collision = view.input_collision()
    if collision is not None:
        return Refusal(
            "input_name_collision",
            422,
            f"input {collision} has the name of a table or view this query can read; rename the input",
            subject=collision,
        )
    try:
        resolved = [resolve(ref, view) for ref in parsed.relations]
        refusal = authorize(parsed, resolved, principal)
    except Exception:
        return catalog_unavailable_refusal()
    return refusal if refusal is not None else parsed
