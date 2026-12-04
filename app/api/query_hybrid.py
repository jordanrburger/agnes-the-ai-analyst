"""Hybrid query endpoint — two-phase BQ registration + DuckDB execution.

This endpoint executes the caller's raw SQL directly against the analytics
connection — no registered-table-name resolution, so no per-table grant
check and no access-policy rewrite ever runs on it (unlike ``POST
/api/query``). Its entire SQL surface is therefore a "direct path" in the
sense ``app/api/query.py``'s ``_bq_guardrail_inputs`` et al. use that term,
so the guardrail here is the ``require_admin_all_surface`` gate below: only
an admin credential with the full (``'all'``) data-read surface may reach
the handler at all (finding K2, RLS review #1979) —
``docs/table-access-policies.md``'s "The admin bypass" is the same rule
applied to this endpoint's whole body instead of to one direct-path
reference inside a larger, otherwise-policied query.
"""

import asyncio
import logging
import time

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.query import _assert_sql_within_length_cap
from app.auth.access import require_admin_all_surface, require_full_data_access
from app.auth.dependencies import _get_db
from connectors.bigquery.labels import job_labels_for
from src.audit_context import note_admin_bypass
from src.audit_helpers import client_kind_from_user
from src.db import get_analytics_db_readonly
from src.remote_query import RemoteQueryEngine, RemoteQueryError, load_config
from src.repositories import (
    audit_repo,
)
from src.result_rows import max_result_bytes
from src.source_access.catalog_names import assert_catalog_names_only
from src.source_access.refusals import (
    refuse_passthrough_bigquery_sql,
    refuse_passthrough_statement,
    refuse_unregistered_bigquery_paths,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/query", tags=["query"])


HYBRID_PASSTHROUGH_HINT = (
    "Hybrid registration reads BigQuery under the service identity, which passthrough mode forbids. "
    "Run the BigQuery part through /api/query or the MCP query tool, which run under your own credential."
)

_GATE_STATUS_CODES = frozenset({"sql_too_long_to_inspect", "catalog_gate_unavailable"})


def _gate_refusal_status(error: RemoteQueryError) -> int:
    status = error.details.get("status")
    if error.details.get("error") in _GATE_STATUS_CODES and isinstance(status, int):
        return status
    return 400


def _policied_tables(sql: str) -> list[str]:
    from app.api.query import resolve_table_dependencies
    from src.repositories import table_registry_repo

    try:
        ids = resolve_table_dependencies(sql, require_resolved=False)
    except Exception:
        logger.warning("query.hybrid: tables of the statement could not be resolved for the audit mark", exc_info=True)
        return []
    registry = table_registry_repo()
    return [t for t in ids if (registry.get(t) or {}).get("access_policy_sql")]


class HybridQueryRequest(BaseModel):
    sql: str
    register_bq: dict[str, str] = {}


@router.post("/hybrid")
async def hybrid_query(
    request: HybridQueryRequest,
    user: dict = Depends(require_admin_all_surface),
    _full_data: dict = Depends(require_full_data_access),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    _assert_sql_within_length_cap(request.sql, *request.register_bq.values())
    if request.register_bq:
        refuse_passthrough_bigquery_sql(
            user, hint=HYBRID_PASSTHROUGH_HINT, statements=request.register_bq.values(), variant="hybrid_register_bq"
        )
    refuse_passthrough_statement(user, request.sql)
    refuse_unregistered_bigquery_paths(user, request.sql)
    assert_catalog_names_only(user, request.sql, admin=True)
    note_admin_bypass(tables=await asyncio.to_thread(_policied_tables, request.sql))
    t0 = time.monotonic()
    bq_table = next(iter(request.register_bq), None) if request.register_bq else None
    resource = (f"hybrid:{bq_table}" if bq_table else "hybrid:multi" if request.register_bq else "hybrid:local")[:256]
    config = load_config()
    analytics = get_analytics_db_readonly()
    try:
        engine = RemoteQueryEngine(
            analytics,
            max_bq_registration_rows=config.get("max_bq_registration_rows", 500_000),
            max_memory_mb=config.get("max_memory_mb", 2048),
            max_result_rows=config.get("max_result_rows", 100_000),
            max_result_bytes=max_result_bytes(),
            timeout_seconds=config.get("timeout_seconds", 300),
        )
        for alias, bq_sql in request.register_bq.items():
            try:
                engine.register_bq(alias, bq_sql, job_labels=job_labels_for(user, "hybrid"), principal=user)
            except RemoteQueryError as e:
                try:
                    audit_repo().log(
                        user_id=user.get("id"),
                        action="query.hybrid",
                        resource=resource,
                        params={
                            "sql_preview": (request.sql or "")[:200],
                            "bq_subqueries_count": len(request.register_bq),
                            "error": f"BQ '{alias}': {e.error_type}: {e}"[:200],
                            "duration_ms": int((time.monotonic() - t0) * 1000),
                        },
                        result="error.400",
                        client_kind=client_kind_from_user(user),
                    )
                except Exception:
                    logger.exception("audit_log write failed for query.hybrid (bq error); continuing")
                raise HTTPException(status_code=400, detail=f"BQ '{alias}': {e.error_type}: {e}") from e
        try:
            result = engine.execute(request.sql)
        except RemoteQueryError as e:
            status = _gate_refusal_status(e)
            try:
                audit_repo().log(
                    user_id=user.get("id"),
                    action="query.hybrid",
                    resource=resource,
                    params={
                        "sql_preview": (request.sql or "")[:200],
                        "bq_subqueries_count": len(request.register_bq),
                        "error": f"Query: {e.error_type}: {e}"[:200],
                        "duration_ms": int((time.monotonic() - t0) * 1000),
                    },
                    result=f"error.{status}",
                    client_kind=client_kind_from_user(user),
                )
            except Exception:
                logger.exception("audit_log write failed for query.hybrid (exec error); continuing")
            raise HTTPException(status_code=status, detail=f"Query: {e.error_type}: {e}") from e
        # bytes_scanned is not directly surfaced by RemoteQueryEngine; deferred TODO.
        rows_returned = len(result.get("rows", [])) if isinstance(result, dict) else None
        # Soft-enforce semantic check (consumption loop), same as `POST /api/query`
        # (`app/api/query.py`) -- placed AFTER execution for the same reason: the
        # statement already ran and `result` is final, so this can only ADD a
        # qualification, never change the answer. `target_engine="duckdb"` is
        # correct unconditionally here (unlike the single-engine endpoint, which
        # tracks which engine ran the statement): a hybrid query always executes
        # as DuckDB SQL against the analytics connection, with any registered BQ
        # subqueries already materialized into local views beforehand.
        # Set before the try: unlike `QueryResponse` (a Pydantic model whose
        # `semantic_validation` field defaults to `None`), `result` is a plain
        # dict with no such field, so a failure inside the call below must not
        # leave the key missing from the response entirely.
        result["semantic_validation"] = None
        try:
            from app.api.semantic_models import semantic_validation_for_query

            result["semantic_validation"] = semantic_validation_for_query(
                request.sql, user, conn, target_engine="duckdb"
            )
        except Exception as exc:
            # Never let an advisory break a delivered result -- see the
            # identical guard in `app/api/query.py` for why this is a
            # warning, not a raised exception.
            logger.warning("semantic validation failed for hybrid query; returning the result without it: %s", exc)
        try:
            audit_repo().log(
                user_id=user.get("id"),
                action="query.hybrid",
                resource=resource,
                params={
                    "sql_preview": (request.sql or "")[:200],
                    "bq_subqueries_count": len(request.register_bq),
                    "bytes_scanned": None,  # deferred — RemoteQueryEngine doesn't expose BQ job metadata
                    "rows_returned": rows_returned,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                },
                result="success",
                client_kind=client_kind_from_user(user),
            )
        except Exception:
            logger.exception("audit_log write failed for query.hybrid; continuing")
        return result
    finally:
        analytics.close()
