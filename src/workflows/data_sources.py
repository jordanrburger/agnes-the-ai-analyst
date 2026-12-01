from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable, Mapping
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, TypeVar

from src.workflows.actions.errors import ActionRefused

logger = logging.getLogger(__name__)

QUERY = "agnes.query"
RECIPIENTS = "agnes.recipients"
SQL_CONTRACTS = frozenset({QUERY, RECIPIENTS})
SEARCH = "agnes.search_collection"

MAX_SQL_CHARS = 20000
MAX_ROWS = 1000
MAX_RESULT_BYTES = 2 * 1024 * 1024
MAX_SEARCH_CHARS = 2000
MAX_TOP_K = 20
DEFAULT_TOP_K = 5

DATA_SOURCE_KINDS = ("agnes_table", "collection")
DATA_DESTINATION_KINDS = ("slack_channel", "linear_issue", "artifact")


def data_disclosure_pairs() -> frozenset[tuple[str, str]]:
    from app.switches import switch_value
    from src.workflows import contracts as contract_registry

    destinations = {*DATA_DESTINATION_KINDS, "email", "jira_project"}
    if switch_value(contract_registry.PHONE_SWITCH):
        destinations.add("phone")
    return frozenset((source, destination) for source in DATA_SOURCE_KINDS for destination in destinations)


def supported_disclosure_pairs() -> frozenset[tuple[str, str]]:
    from src.workflows.validator import supported_disclosure_pairs as combined

    return combined()


def static_sql_problem(sql: Any) -> str | None:
    if not isinstance(sql, str) or not sql.strip():
        return "the query is empty"
    if len(sql) > MAX_SQL_CHARS:
        return f"the query is over {MAX_SQL_CHARS} characters"
    from fastapi import HTTPException

    from app.api.query import _assert_select_only

    try:
        _assert_select_only(sql.strip().lower())
    except HTTPException as exc:
        detail = exc.detail
        return str(detail.get("message") or detail.get("reason") or detail) if isinstance(detail, dict) else str(detail)
    except ValueError as exc:
        return str(exc)
    return None


def _identity(table_id: str, row: Mapping[str, Any] | None) -> str:
    stamp = row.get("registered_at") if row else None
    text = stamp.isoformat() if stamp is not None and hasattr(stamp, "isoformat") else (str(stamp) if stamp else "")
    return f"{table_id}@{text}"


def identities_in_scope(sql: str) -> dict[str, str]:
    from fastapi import HTTPException

    from app.api.query import UnresolvedTableDependency, resolve_table_dependencies
    from src.repositories import table_registry_repo

    try:
        ids = resolve_table_dependencies(sql, require_resolved=True)
    except UnresolvedTableDependency as exc:
        raise ActionRefused(f"the query reads {exc}, which is not a registered table", code="sql_table_unresolved") from exc
    except (HTTPException, ValueError) as exc:
        raise ActionRefused(f"the tables of this query cannot be identified: {exc}", code="sql_table_unresolved") from exc
    registry = table_registry_repo()
    return {table_id: _identity(table_id, registry.get(table_id)) for table_id in ids}


def table_identities(sql: str) -> dict[str, str]:
    from src.table_registry_read_scope import table_registry_read_scope

    with table_registry_read_scope():
        return identities_in_scope(sql)


def table_id_of(identity: str) -> str:
    return identity.rpartition("@")[0]


def query_sources(sql: Any) -> list[dict[str, Any]]:
    unknown: list[dict[str, Any]] = [{"kind": "agnes_table", "binding": None, "value": None}]
    if static_sql_problem(sql) is not None:
        return unknown
    try:
        ids = table_identities(str(sql))
    except Exception:
        logger.warning("workflow data reads: the tables of a query could not be resolved", exc_info=True)
        return unknown
    return [{"kind": "agnes_table", "binding": None, "value": table_id} for table_id in sorted(ids)]


def owner_user(user_id: str) -> dict[str, Any]:
    from src.repositories import users_repo

    user = users_repo().get_by_id(user_id)
    if user is None or user.get("active") is False:
        raise ActionRefused("the workflow owner's account is not available", code="owner_inactive")
    return dict(user)


_T = TypeVar("_T")


def _as_run_owner(fn: Callable[[], _T]) -> _T:
    from app.auth.elevation import run_unnarrowed

    return run_unnarrowed(fn)


def owner_can_read_table(user_id: str, table_id: str) -> bool:
    from src.rbac import can_access_table
    from src.repositories import users_repo

    user = users_repo().get_by_id(user_id)
    if user is None or user.get("active") is False:
        return False
    return bool(_as_run_owner(lambda: can_access_table(user, table_id)))


def owner_can_read_collection(user_id: str, collection_id: str) -> bool:
    from src.ingest.document_source_access import reserved_connection_id
    from src.repositories import file_corpora_repo, users_repo
    from src.sharepoint_access.scope import read_scope_for_request

    user = users_repo().get_by_id(user_id)
    if user is None or user.get("active") is False:
        return False
    if reserved_connection_id(collection_id) or file_corpora_repo().get(collection_id) is None:
        return False
    return bool(_as_run_owner(lambda: read_scope_for_request(user).can_read_corpus(collection_id)))


def in_scope_runner() -> Any:
    from app.api import query as catalog

    return catalog.run_catalog_query.__wrapped__


def run_pinned_query(sql: str, pinned: list[str], user: dict[str, Any]) -> tuple[Any, list[str]]:
    from app.api import query as catalog
    from src.result_rows import result_bytes_budget
    from src.sql_gate.parse import inspection_scope
    from src.table_registry_read_scope import table_registry_read_scope

    with table_registry_read_scope(), inspection_scope(), result_bytes_budget(MAX_RESULT_BYTES):
        found = identities_in_scope(sql)
        require_pinned(found, pinned)
        result = in_scope_runner()(sql, user=user, max_rows=MAX_ROWS, timeout_s=catalog.query_timeout_s())
    try:
        after = table_identities(sql)
    except ActionRefused:
        after = {}
    if sorted(after.values()) != sorted(found.values()):
        raise ActionRefused("a table changed while the query was reading it", code="tables_changed")
    return result, sorted(found)


def run_named_query(
    sql: str, named: list[str], user: dict[str, Any], *, max_rows: int, max_bytes: int
) -> tuple[Any, list[str]]:
    from app.api import query as catalog
    from src.result_rows import result_bytes_budget
    from src.sql_gate.parse import inspection_scope
    from src.table_registry_read_scope import table_registry_read_scope

    with table_registry_read_scope(), inspection_scope(), result_bytes_budget(max_bytes):
        found = identities_in_scope(sql)
        require_named(found, named)
        result = _as_run_owner(
            lambda: in_scope_runner()(sql, user=user, max_rows=max_rows, timeout_s=catalog.query_timeout_s())
        )
    try:
        after = table_identities(sql)
    except ActionRefused:
        after = {}
    if sorted(after.values()) != sorted(found.values()):
        raise ActionRefused("a table changed while the query was reading it", code="tables_changed")
    return result, sorted(found)


def require_named(found: Mapping[str, str], named: list[str]) -> None:
    allowed = {str(identity) for identity in named}
    allowed_ids = {table_id_of(identity) for identity in allowed}
    outside = sorted(table_id for table_id in found if table_id not in allowed_ids)
    if outside:
        raise ActionRefused(
            f"the query reads {', '.join(outside)}, which this step does not name; "
            "query only the tables listed for this step",
            code="table_not_named",
        )
    if not found:
        raise ActionRefused("the query reads no table this step names", code="table_not_named")
    changed = sorted(table_id for table_id, identity in found.items() if identity not in allowed)
    if changed:
        raise ActionRefused(
            f"{', '.join(changed)} changed since the workflow was activated; activate the workflow again",
            code="tables_changed",
        )


def require_pinned(found: Mapping[str, str], pinned: list[str]) -> None:
    if sorted(found.values()) != sorted(str(p) for p in pinned):
        raise ActionRefused(
            "the tables this query reads are not the tables pinned when the workflow was activated; "
            "activate the workflow again",
            code="tables_changed",
        )


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).hex()
    if isinstance(value, Mapping):
        return {str(key).replace("\x00", ""): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_plain(item) for item in value]
    return str(value).replace("\x00", "")


def shape_query_result(
    result: Any, table_ids: list[str], *, max_rows: int = MAX_ROWS, max_bytes: int = MAX_RESULT_BYTES
) -> dict[str, Any]:
    rows: list[list[Any]] = []
    columns = [str(column) for column in result.columns]
    sources = [f"agnes_table:{table_id}" for table_id in sorted(table_ids)]
    size = len(json.dumps({"columns": columns, "sources": sources}, separators=(",", ":")).encode("utf-8")) + 128
    if size > max_bytes:
        return {"columns": [], "rows": [], "row_count": 0, "truncated": True, "sources": []}
    truncated = bool(getattr(result, "truncated", False))
    for raw in result.rows:
        if len(rows) >= max_rows:
            truncated = True
            break
        row = [_plain(value) for value in raw]
        cost = len(json.dumps(row, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1
        if size + cost > max_bytes:
            truncated = True
            break
        size += cost
        rows.append(row)
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "sources": sources,
    }


def search_collection(
    user_id: str, collection_id: str, query: str, top_k: int, *, with_file_id: bool = False
) -> list[dict[str, Any]]:
    from src.audience_classes import text_withheld_collection_ids
    from src.ingest.document_source_access import reserved_connection_id
    from src.ingest.retrieval import search_with_meta
    from src.sharepoint_access.scope import read_scope_for_request

    user = owner_user(user_id)
    scope = read_scope_for_request(user)
    if reserved_connection_id(collection_id) or not scope.can_read_corpus(collection_id):
        raise ActionRefused("the workflow owner cannot read this collection", code="collection_not_readable")
    if collection_id in text_withheld_collection_ids(user, [collection_id]):
        return []
    meta = search_with_meta(scope.narrowed([collection_id]), query, k=top_k)
    return [
        {
            "text": str(hit.get("text") or "").replace("\x00", ""),
            "filename": hit.get("filename"),
            "score": hit.get("score"),
            "source_url": hit.get("source_url"),
        }
        | ({"file_id": hit.get("file_id")} if with_file_id else {})
        for hit in meta["results"][:top_k]
    ]
