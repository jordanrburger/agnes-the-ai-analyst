"""Admin telemetry endpoints: /api/admin/telemetry/*.

Phase C.1: GET /api/admin/telemetry/export — stream telemetry export as csv|json|parquet
Phase C.3: POST /api/admin/telemetry/ask  — LLM Text-to-SQL over usage_* tables
Phase C.4: POST /api/admin/telemetry/reprocess, POST /api/admin/telemetry/prune

All endpoints admin-only. Export writes one audit_log row per call.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import time
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import islice
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.api.spooled_response import SpooledResponse, SpoolSink, discard_spool, new_spool, read_spool
from app.api.v2_arrow import finalized
from app.auth.access import require_admin
from app.auth.super_admin import audit_viewer_id, can_read_transcripts, reads_transcript_derived
from app.instance_config import get_usage_export_statement_timeout_ms
from connectors.llm.anthropic_provider import AnthropicExtractor
from connectors.llm.exceptions import (
    LLMAuthError,
    LLMFormatError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMTimeoutError,
)
from connectors.llm.factory import (
    CURRENT_CLAUDE_MODELS,
    _load_ai_config_or_none,
    create_vertex_extractor,
    vertex_config_or_none,
)
from connectors.llm.routing import (
    CALL_SITE_DEFAULTS,
    CLAUDE_ONLY_WORKLOADS,
    DERIVED_CALL_SITES,
    MODEL_ONLY_WORKLOADS,
    RESOLVER_PURPOSES,
    TIERS,
    call_site_defaults,
    derived_route,
    fallback_targets,
    followed_route_key,
    follows_routes,
    resolve_route,
    resolve_target,
    resolve_tier,
    resolver_purpose,
    route_followed,
    route_key,
    route_model,
    routing_enabled,
    tier_of,
)
from src.audit_helpers import log_safe
from src.chat_cost import CHAT_COST_WINDOWS, build_payload, window_since
from src.llm_context_windows import context_window
from src.llm_pricing import aggregate_cost_usd, known_model, resolve_price, resolve_price_key
from src.next_actions import extract_next_actions, normalize_suggestion
from src.repositories import (
    RequiresPostgresBackend,
    audit_repo,
    usage_repo,
    use_pg,
)
from src.usage_ask import (
    RESPONSE_SCHEMA,
    TRANSCRIPT_DERIVED_EVENT_COLUMNS,
    build_prompt,
    system_prompt,
    transcript_column_refusal,
    validate_select_only,
)
from src.usage_events import collect_server_events

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/telemetry", tags=["admin-telemetry"])

_FORMATS = ("csv", "json", "parquet")
_PARQUET_ROW_GROUP_ROWS = 2_000


@router.get("/export")
def export_usage(
    format: Literal["csv", "json", "parquet"] = Query("csv"),
    since: str | None = Query(None, description="ISO date or datetime; events with occurred_at >= since"),
    until: str | None = Query(None, description="ISO date or datetime; events with occurred_at < until"),
    user_id: str | None = Query(None, description="Filter to a single user_id"),
    source: Literal["curated", "flea", "builtin"] | None = Query(None),
    user: dict = Depends(require_admin),
):
    """Stream usage_events filtered by since/until/user_id/source.

    Reads through the backend-aware repository factory so the export
    reflects the active state backend (DuckDB or Postgres), not the
    always-DuckDB request connection (#513/#518 bug class).

    CSV: standard library `csv.writer`, one row per event with all columns.
    JSON: NDJSON (one JSON object per line) — easier to pipe + tail.
    Parquet: pyarrow, one row group per chunk of rows (engine-agnostic).
    Every format is written to an anonymous temporary file before the response
    starts, so a failed database read answers an error, not a short body. The
    Postgres backend feeds that file from a server-side cursor.
    """
    audit_params = {
        "format": format,
        "since": since,
        "until": until,
        "user_id": user_id,
        "source": source,
    }
    log_export = partial(log_safe, user_id=user.get("id"), action="usage.export", client_kind="web")
    filters: dict = {"username": user_id, "source": source}
    for name, value in (("since", since), ("until", until)):
        if value:
            try:
                filters[name] = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                log_export(params={**audit_params, "row_count": 0}, result="error")
                raise HTTPException(status_code=400, detail=f"invalid {name}: {value}") from None

    try:
        response, row_count = _export_response(format, filters, user)
    except TimeoutError:
        log_export(params={**audit_params, "row_count": 0}, result="error.timeout")
        raise HTTPException(status_code=504, detail="export timed out; narrow the since/until window") from None
    except Exception:
        log_export(params={**audit_params, "row_count": 0}, result="error")
        raise
    log_export(params={**audit_params, "row_count": row_count}, result="success")
    return response


def _export_response(format, filters, user) -> tuple[SpooledResponse, int]:
    masked = not reads_transcript_derived(user)
    cols, source_rows = usage_repo().export_events(filters, timeout_ms=get_usage_export_statement_timeout_ms())
    try:
        rows = _without_transcript_columns(cols, source_rows, user.get("id")) if masked else source_rows
        result = _spooled_response(format, cols, rows)
    except BaseException:
        try:
            source_rows.close()
        except Exception:
            logger.warning("closing the usage export cursor after a failed export raised", exc_info=True)
        raise
    try:
        source_rows.close()
    except BaseException:
        result[0].discard()
        raise
    return result


def _without_transcript_columns(cols, rows, own_id):
    masked = {index for index, name in enumerate(cols) if name in TRANSCRIPT_DERIVED_EVENT_COLUMNS}
    owner = cols.index("user_id") if "user_id" in cols else None
    for row in rows:
        if not masked or (owner is not None and own_id and row[owner] == own_id):
            yield row
        else:
            yield tuple(None if index in masked else value for index, value in enumerate(row))


def _spool_csv(cols, rows, sink) -> int:
    writer = csv.writer(sink)
    writer.writerow(cols)
    row_count = 0
    for row in rows:
        writer.writerow(row)
        row_count += 1
    return row_count


def _spool_ndjson(cols, rows, sink) -> int:
    row_count = 0
    for row in rows:
        d = {}
        for k, v in zip(cols, row):
            if isinstance(v, datetime):
                d[k] = v.isoformat()
            else:
                d[k] = v
        sink.write(json.dumps(d) + "\n")
        row_count += 1
    return row_count


def _spool_text(spool_rows):
    def spool(cols, rows, sink) -> int:
        text = io.TextIOWrapper(io.BufferedWriter(SpoolSink(sink)), encoding="utf-8", newline="")
        row_count = spool_rows(cols, rows, text)
        text.flush()
        text.detach().flush()
        return row_count

    return spool


def _chunks(rows, size):
    iterator = iter(rows)
    while chunk := list(islice(iterator, size)):
        yield chunk


def _merged_type(left, right):
    import pyarrow as pa

    if left.equals(right):
        return left
    if pa.types.is_null(left):
        return right
    if pa.types.is_null(right):
        return left
    numeric = (pa.types.is_boolean, pa.types.is_integer, pa.types.is_floating)
    if any(check(left) for check in numeric) and any(check(right) for check in numeric):
        return pa.int64() if pa.types.is_integer(left) and pa.types.is_integer(right) else pa.float64()
    if pa.types.is_list(left) and pa.types.is_list(right):
        return pa.list_(_merged_type(left.value_type, right.value_type))
    if pa.types.is_struct(left) and pa.types.is_struct(right):
        left_fields = {left.field(i).name: left.field(i).type for i in range(left.num_fields)}
        right_fields = {right.field(i).name: right.field(i).type for i in range(right.num_fields)}
        return pa.struct(
            [
                (name, _merged_type(left_fields.get(name, pa.null()), right_fields.get(name, pa.null())))
                for name in sorted(left_fields.keys() | right_fields.keys())
            ]
        )
    raise TypeError(f"usage_events export: incompatible column types {left} and {right}")


def _inferred_table(records):
    import pyarrow as pa

    try:
        return pa.Table.from_pylist(records)
    except (pa.ArrowInvalid, pa.ArrowTypeError):
        names = list(records[0])
        types = {name: pa.null() for name in names}
        for record in records:
            for name in names:
                types[name] = _merged_type(types[name], _value_type(record[name]))
        return pa.Table.from_pylist(records, schema=pa.schema(list(types.items())))


def _value_type(value):
    import pyarrow as pa

    if value is None:
        return pa.null()
    if isinstance(value, bool):
        return pa.bool_()
    if isinstance(value, int):
        return pa.int64()
    if isinstance(value, float):
        return pa.float64()
    if isinstance(value, str):
        return pa.string()
    if isinstance(value, dict):
        return pa.struct([(str(key), _value_type(value[key])) for key in sorted(value)])
    if isinstance(value, list):
        element = pa.null()
        for item in value:
            element = _merged_type(element, _value_type(item))
        return pa.list_(element)
    return pa.infer_type([value])


def _conformed(table, schema):
    import pyarrow as pa

    if table.schema.equals(schema):
        return table
    return pa.Table.from_pylist(table.to_pylist(), schema=schema)


def _merged_schema(merged, schema):
    import pyarrow as pa

    return pa.schema([pa.field(f.name, _merged_type(f.type, schema.field(f.name).type)) for f in merged])


def _stage_slices(cols, rows, staging_sink):
    import pyarrow as pa

    segments: list[tuple[int, int]] = []
    schema = None
    row_count = 0
    for chunk in _chunks(rows, _PARQUET_ROW_GROUP_ROWS):
        table = _inferred_table([dict(zip(cols, row)) for row in chunk])
        start = staging_sink.tell()
        with finalized(pa.ipc.new_stream(staging_sink, table.schema)) as writer:
            writer.write_table(table)
        segments.append((start, staging_sink.tell() - start))
        schema = table.schema if schema is None else _merged_schema(schema, table.schema)
        row_count += table.num_rows
    return segments, schema, row_count


def _spool_parquet(cols, rows, sink) -> int:
    import pyarrow as pa
    import pyarrow.parquet as pq

    staging = new_spool()
    try:
        segments, schema, row_count = _stage_slices(cols, rows, SpoolSink(staging))
        if schema is None:
            empty = pa.table({c: pa.array([], type=pa.string()) for c in cols})
            with finalized(pq.ParquetWriter(SpoolSink(sink), empty.schema)) as parquet:
                parquet.write_table(empty)
            return 0
        with finalized(pq.ParquetWriter(SpoolSink(sink), schema)) as parquet:
            for start, length in segments:
                parquet.write_table(
                    _conformed(pa.ipc.open_stream(read_spool(staging, start, length)).read_all(), schema)
                )
        return row_count
    finally:
        discard_spool(staging)


_SPOOLED_FORMATS = {
    "csv": (_spool_text(_spool_csv), "text/csv", "usage_events.csv"),
    "json": (_spool_text(_spool_ndjson), "application/x-ndjson", "usage_events.ndjson"),
    "parquet": (_spool_parquet, "application/octet-stream", "usage_events.parquet"),
}


def _spooled_response(format, cols, rows) -> tuple[SpooledResponse, int]:
    spool_rows, media_type, filename = _SPOOLED_FORMATS[format]
    spool = new_spool()
    try:
        row_count = spool_rows(cols, rows, spool)
        response = SpooledResponse(
            spool,
            media_type=media_type,
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )
    except BaseException:
        discard_spool(spool)
        raise
    return response, row_count


# ---------------------------------------------------------------------------
# POST /api/admin/telemetry/ask — LLM Text-to-SQL (Phase C.3)
# ---------------------------------------------------------------------------

_ASK_MODEL = os.environ.get("USAGE_ASK_MODEL", "claude-haiku-5-5")


def ask_legacy_model() -> str:
    return _ASK_MODEL


_ASK_ROW_CAP = 1000
_ASK_TIMEOUT_MS = 30_000


def _sql_hash(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8", "surrogatepass")).hexdigest()


@router.post("/ask")
def ask_usage(
    payload: dict = Body(...),
    user: dict = Depends(require_admin),
):
    """Translate a natural-language question to SELECT-only SQL via Anthropic + execute.

    The prompt asks for the active backend's dialect and the validated
    SELECT runs through the repository factory, so a Postgres-backed
    instance answers from Postgres — not the orphaned DuckDB file.

    Returns the generated SQL even when validation rejects it, so the
    admin sees what the LLM tried.
    """
    question = (payload.get("question") or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question is required")
    if len(question) > 1000:
        raise HTTPException(status_code=400, detail="question too long (>1000 chars)")

    vertex = vertex_config_or_none()
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key and not vertex:
        raise HTTPException(
            status_code=503,
            detail=(
                "ANTHROPIC_API_KEY is not configured on the server. Set it in "
                "instance env / .env_overlay, or configure ai.provider: vertex."
            ),
        )

    dialect = "postgresql" if use_pg() else "duckdb"
    from src.observability.llm_context import llm_context

    try:
        # Constructed inside the error boundary: the SDK import is deferred
        # to first use, so client construction is a failure point too — an
        # escaped exception here would surface as an unhandled 500 instead
        # of this endpoint's documented LLM-failure response. t0 is taken
        # after construction so the reported llm_ms stays the API call.
        model = route_model("admin_ask", "telemetry_ask", legacy_model=ask_legacy_model())
        extractor: AnthropicExtractor
        if vertex:
            extractor = create_vertex_extractor(model)
        else:
            extractor = AnthropicExtractor(api_key=api_key, model=model)
        t0 = time.monotonic()
        with llm_context(workload="admin_ask", purpose="telemetry_ask", user_id=user.get("id")):
            llm_out = extractor.extract_json(
                prompt=build_prompt(question),
                max_tokens=1024,
                json_schema=RESPONSE_SCHEMA,
                schema_name="usage_ask_response",
                system=system_prompt(dialect),
            )
    except LLMAuthError as exc:
        raise HTTPException(status_code=503, detail="ANTHROPIC_API_KEY is invalid") from exc
    except LLMRateLimitError as exc:
        raise HTTPException(status_code=503, detail="LLM rate limit — try again in a moment") from exc
    except LLMTimeoutError as exc:
        raise HTTPException(status_code=503, detail="LLM timeout — try again") from exc
    except LLMRefusalError as exc:
        raise HTTPException(status_code=400, detail="LLM refused the request (probably an unsafe question)") from exc
    except LLMFormatError as exc:
        raise HTTPException(status_code=502, detail="LLM returned non-JSON output — try rephrasing") from exc
    except Exception as e:
        logger.exception("usage.ask LLM call failed")
        raise HTTPException(status_code=502, detail=f"LLM call failed: {e}") from e
    llm_ms = int((time.monotonic() - t0) * 1000)

    sql = llm_out.get("sql") or ""
    rationale = llm_out.get("rationale") or ""

    try:
        validated = validate_select_only(sql, dialect)
    except ValueError as e:
        # Return 200 with rejection details so admin sees what the LLM tried.
        log_safe(
            user_id=user.get("id"),
            action="usage.ask",
            params={
                "question_chars": len(question),
                "sql_hash": _sql_hash(sql),
                "rejected": str(e).split(":", 1)[0],
                "llm_ms": llm_ms,
            },
            result="error.invalid_sql",
        )
        return {
            "question": question,
            "sql": sql,
            "rationale": rationale,
            "rejected": str(e),
            "rows": None,
            "row_count": 0,
            "llm_ms": llm_ms,
        }

    refusal = None if reads_transcript_derived(user) else transcript_column_refusal(validated.sql, dialect)
    if refusal is not None:
        return {
            "question": question,
            "sql": validated.sql,
            "rationale": rationale,
            "rejected": refusal,
            "rows": None,
            "row_count": 0,
            "llm_ms": llm_ms,
        }

    audit_params: dict[str, Any] = {
        "question_chars": len(question),
        "sql_hash": _sql_hash(validated.sql),
        "tables": list(validated.tables),
        "llm_ms": llm_ms,
    }
    exec_t0 = time.monotonic()
    try:
        cols, rows = usage_repo().execute_readonly_select(
            validated.sql, max_rows=_ASK_ROW_CAP + 1, timeout_ms=_ASK_TIMEOUT_MS
        )
    except Exception as e:
        logger.exception("usage.ask SQL execution failed")
        timed_out = isinstance(e, TimeoutError)
        log_safe(
            user_id=user.get("id"),
            action="usage.ask",
            params={**audit_params, "error": type(e).__name__, "timed_out": timed_out},
            result="error.exec_failed",
        )
        if timed_out:
            raise HTTPException(
                status_code=400, detail=f"SQL execution timed out after {_ASK_TIMEOUT_MS // 1000} s"
            ) from None
        raise HTTPException(status_code=400, detail=f"SQL execution failed: {e}") from e
    exec_ms = int((time.monotonic() - exec_t0) * 1000)
    truncated = len(rows) > _ASK_ROW_CAP
    row_dicts = [
        {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in zip(cols, r)} for r in rows[:_ASK_ROW_CAP]
    ]

    log_safe(
        user_id=user.get("id"),
        action="usage.ask",
        params={**audit_params, "row_count": len(row_dicts), "truncated": truncated, "exec_ms": exec_ms},
        result="success",
    )

    return {
        "question": question,
        "sql": validated.sql,
        "rationale": rationale,
        "columns": cols,
        "rows": row_dicts,
        "row_count": len(row_dicts),
        "truncated": truncated,
        "llm_ms": llm_ms,
        "exec_ms": exec_ms,
    }


# ---------------------------------------------------------------------------
# POST /api/admin/telemetry/reprocess — force re-extraction (Phase C.4)
# ---------------------------------------------------------------------------


def _requeue_projections() -> dict[str, int]:
    from app.worker.kinds_client_session_projection import requeue_all_projections
    from src.repositories import RequiresPostgresBackend

    try:
        queued, failed = requeue_all_projections()
    except RequiresPostgresBackend:
        return {"projections_requeued": 0, "projections_failed": 0}
    return {"projections_requeued": queued, "projections_failed": failed}


@router.post("/reprocess")
def reprocess_usage(
    user: dict = Depends(require_admin),
):
    """Force re-extraction of all sessions for the usage processor.

    DELETEs:
      - session_processor_state WHERE processor_name='usage' (so the next
        scheduler tick re-scans every JSONL) + processor_name='marketplace_rollup_30d'
        (forces 30d window rebuild on the next tick)
      - usage_events
      - usage_session_summary
      - usage_tool_daily (legacy)
      - usage_marketplace_item_daily
      - usage_marketplace_item_window

    Verification processor's state untouched (composite PK isolates each processor).
    Audit-logged with deleted-row counts.
    """
    counts = {}
    try:
        # Single atomic reset: the usage rollups AND the matching processor
        # checkpoints are cleared in one transaction so a failure can't leave
        # the scheduler half-reset (processor state gone, usage data retained).
        reset = usage_repo().reset_all(clear_processors=["usage", "marketplace_rollup_30d"])
        counts["state_rows"] = reset["state_rows"]
        counts["events"] = reset["events"]
        counts["summaries"] = reset["session_summary"]
        counts["tool_daily"] = reset["tool_daily"]
        counts["marketplace_item_daily"] = reset["marketplace_item_daily"]
        counts["marketplace_item_window"] = reset["marketplace_item_window"]
    except Exception as e:
        logger.exception("reprocess failed")
        raise HTTPException(status_code=500, detail=f"reprocess failed: {e}") from e

    # Full rebuild (since_day=None) immediately re-establishes a consistent
    # rollup state — #728. Right after reset_all, usage_events is empty (the
    # next scheduler tick re-scans every session jsonl and repopulates it);
    # the real payoff is that any FUTURE rollup rebuild that finds re-ingested
    # history covers it in full, since the free-function's old "since_day=None
    # -> today-7" default (the bug this PR fixes) used to leave days 8+ back
    # empty forever after a reprocess. Best-effort: a failure here shouldn't
    # fail the reprocess request itself (the reset already succeeded).
    try:
        usage_repo().rebuild_rollups(force_30d=True)
    except Exception:
        logger.exception("usage rollup rebuild after reprocess failed; continuing")

    projections = {"projections_requeued": 0, "projections_failed": 0}
    try:
        projections = _requeue_projections()
    except Exception:
        logger.exception("session projection requeue after reprocess failed; continuing")

    try:
        audit_repo().log(
            user_id=user.get("id"),
            action="usage.reprocess",
            params={**counts, **projections},
            result="success",
        )
    except Exception:
        logger.exception("audit_log write failed for usage.reprocess; continuing")

    return {"status": "ok", "deleted": counts, **projections}


# ---------------------------------------------------------------------------
# POST /api/admin/telemetry/prune — retention-based event pruning (Phase C.4)
# ---------------------------------------------------------------------------

# Most expired rows ONE prune call deletes on the DuckDB app-state backend, oldest first; the daily job carries a
# larger backlog over to its next runs. duckdb 1.5.2 aborts the whole process at the next checkpoint when a single
# delete (nearly) empties a large usage_events table (see UsageRepository.delete_older_than). A call this size took
# about 5 s on a laptop even with a distinct key per row in every indexed column (100,000 took about 12 s), well
# inside the scheduler's 60 s request timeout. Postgres has no such limit.
_DUCKDB_PRUNE_MAX_ROWS = 50_000


def _prune_batch_limit() -> int | None:
    """Rows one prune call may delete: capped on the DuckDB app-state backend, unlimited on Postgres."""
    return None if use_pg() else _DUCKDB_PRUNE_MAX_ROWS


@router.post("/prune")
def prune_usage(
    user: dict = Depends(require_admin),
):
    """Delete usage_events older than the configured retention window.

    Window source: ``USAGE_EVENTS_RETENTION_DAYS`` env var (back-compat), or
    ``retention.usage_events_days`` in instance.yaml (Track E3 Slice 1) —
    see ``app.instance_config.get_usage_events_retention_days``. Default
    retention: unset or ``0`` → no pruning (forever). Daily rollup tables
    untouched — they're tiny and lossy-by-design.

    On the DuckDB app-state backend one call deletes at most a fixed number of
    expired rows, oldest first; ``capped`` is true in the response when it
    stopped at that limit, and the daily job carries on with the rest on its
    next runs. Postgres deletes every expired row in one call.
    """
    from app.instance_config import get_usage_events_retention_days

    retention = get_usage_events_retention_days()
    if retention <= 0:
        return {"status": "skipped", "reason": "usage_events retention window unset or 0"}
    limit = _prune_batch_limit()
    try:
        deleted = usage_repo().delete_older_than(retention, limit=limit)
        after = usage_repo().count_events()
    except Exception as e:
        logger.exception("prune failed")
        raise HTTPException(status_code=500, detail=f"prune failed: {e}") from e
    # Stopped at the cap, so there may be more: the next run continues. Never true on Postgres, which has no cap.
    capped = limit is not None and deleted >= limit
    if capped:
        logger.info(
            "usage prune stopped at its per-run cap of %d rows (DuckDB app-state backend); "
            "the table now holds %d events and the next runs continue",
            limit,
            after,
        )

    try:
        audit_repo().log(
            user_id=user.get("id"),
            action="usage.prune",
            params={"retention_days": retention, "deleted": deleted, "remaining": after, "capped": capped},
            result="success",
        )
    except Exception:
        logger.exception("audit_log write failed for usage.prune; continuing")

    return {"status": "ok", "retention_days": retention, "deleted": deleted, "remaining": after, "capped": capped}


# Alias kept for the two sibling endpoints below (llm_cost, feedback) that
# validate/derive `since` inline rather than through src/chat_cost.py.
_CHAT_COST_WINDOWS = CHAT_COST_WINDOWS


@router.get("/chat-cost")
def chat_cost(
    request: Request,
    window: str = Query("7d", description="1d|7d|30d|all"),
    user: str | None = Query(None, description="Restrict to one session owner's email."),
    limit: int = Query(50, ge=1, le=500, description="Max (session, model) rows."),
    admin: dict = Depends(require_admin),
):
    """Measured cost of chat sessions, split by cached vs uncached tokens.

    The point of this route is that it MEASURES rather than models. A cost
    comparison between two agent workflows (say, one that loads business
    definitions from a governed semantic layer once per session against one
    that carries them by hand) turns almost entirely on how a re-read of a
    large cached prefix is priced: at the full input rate it dominates the
    bill, at the real cached rate (~0.1x) it nearly vanishes. Both figures
    come from ``chat_messages`` here, per model, so nobody has to guess.

    ``cache_accounting`` per row, and ``notes`` overall, say out loud when a
    zero is not a measurement: rows written before migration 0092 carry no
    cache figures at all, and a "0 cached tokens" that means "unrecorded" is
    exactly the mistake this route exists to stop.

    The same rows carry the session's measured LLM latency — ``llm_calls``,
    ``llm_duration_ms`` (request start → last upstream byte, summed) and
    ``llm_ttfb_ms`` (request start → first upstream byte, summed), as the
    secret broker measured them per completion — with the per-call
    averages derived here and ``timing_accounting`` playing the same
    honesty role for them (migration 0117: NULL is unknown, not instant).
    """
    if window not in CHAT_COST_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {sorted(CHAT_COST_WINDOWS)}")
    since = window_since(window)

    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None:
        raise HTTPException(status_code=503, detail="chat_unavailable: this instance has no chat repository")

    # RequiresPostgresBackend deliberately surfaces: app/main.py turns it into
    # a typed 501 (the prompt-cache columns are Postgres-only under A3), which
    # is the honest answer here — never cache-blind zeros.
    rows = repo.cost_breakdown(since=since, user_email=user, limit=limit)

    # Per-model pricing, the accounting labels, and the totals/notes
    # arithmetic all live in src/chat_cost.py — the same builder the
    # self-service GET /api/chat/sessions/{chat_id}/cost route uses, so the
    # two never compute a session's cost by slightly different rules.
    payload = build_payload(rows, window=window, since=since)
    payload["notes"].insert(
        0,
        "Chat only. For every workload (builders, extraction, corporate memory, …) see "
        "GET /api/admin/telemetry/llm-cost.",
    )

    try:
        audit_repo().log(
            user_id=admin.get("id"),
            action="usage.chat_cost",
            params={"window": window, "user": user, "row_count": len(payload["sessions"])},
            result="success",
            client_kind="web",
        )
    except Exception:
        logger.exception("audit_log write failed for usage.chat_cost; continuing")

    return payload


_LLM_COST_GROUPS = ("workload", "agent", "user", "model", "purpose")

PERSONAL_CALLS_NOTE = (
    "Calls made for a person's own memory are listed only to that person, and a standing instruction's capture "
    "call only to that person and to whoever may read that conversation; llm-cost totals include them."
)


def _llm_calls_repo() -> Any:
    """Resolve the Postgres-only ledger repository AS A DEPENDENCY.

    Not inside the handler body: FastAPI resolves dependencies before it
    validates query parameters, so raising here is what makes a DuckDB-backed
    instance answer the typed ``501`` before ``window``/``by`` (or any other
    parameter) is even looked at — the same pattern
    ``app/api/semantic_feedback.py::_feedback_repo`` established.
    """
    from src.repositories import llm_calls_repo

    return llm_calls_repo()


def _feedback_repo() -> Any:
    """Resolve the Postgres-only ``chat_message_feedback`` repository AS A
    DEPENDENCY — same reasoning as :func:`_llm_calls_repo` above."""
    from src.repositories import chat_message_feedback_repo

    return chat_message_feedback_repo()


_NEXT_ACTIONS_CONTENT_CAP = 50000
#: Most accept/offer events one read walks (keyset-paged, newest included).
_NEXT_ACTIONS_EVENT_CAP = 200000


def summarise_next_actions(
    accepts: list[dict],
    offers: list[dict],
    contents: list[str],
    *,
    window: str,
    capped: bool,
    events_capped: bool = False,
) -> dict[str, Any]:
    """The numbers behind GET /api/admin/telemetry/next-actions. Pure: takes the
    three reads, returns the response body."""
    offered = {"model": sum(len(extract_next_actions(c)) for c in contents), "memory": len(offers)}
    accepted = {"model": 0, "memory": 0}
    edited = {"model": 0, "memory": 0}
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for ev in accepts:
        p = ev.get("props") or {}
        source = "memory" if p.get("source") == "memory" else "model"
        accepted[source] += 1
        if p.get("edited"):
            edited[source] += 1
        text = str(p.get("text") or "").strip()
        if not text:
            continue
        g = groups.setdefault((normalize_suggestion(text), source), {"spellings": {}, "users": set(), "count": 0})
        g["spellings"][text] = g["spellings"].get(text, 0) + 1
        g["users"].add(ev.get("user_id") or ev.get("username"))
        g["count"] += 1
    top = sorted(
        (
            {
                "text": max(g["spellings"], key=g["spellings"].get),
                "source": source,
                "users": len(g["users"]),
                "count": g["count"],
            }
            for (_key, source), g in groups.items()
        ),
        key=lambda r: (-r["users"], -r["count"], r["text"]),
    )[:10]
    rate = {s: (round(accepted[s] / offered[s], 3) if offered[s] else None) for s in ("model", "memory")}
    notes = [
        (
            "offered.model is derived from the next_actions blocks persisted in assistant messages; "
            "offered.memory counts chat.next_action.offer events; accepted/edited count "
            "chat.next_action.accept events (edited = the reader changed the text before sending)."
        ),
        "The memory chip always sits third, so its rate is not directly comparable to the first model chip's.",
        (
            "Units: offered.model counts every chip line persisted in a web answer (one per reader for a "
            "single-reader session); offered.memory counts one offer per "
            "reader, turn and item. Compare per chip, not across sources as a whole."
        ),
    ]
    if capped:
        notes.append(
            f"offered.model was capped at {_NEXT_ACTIONS_CONTENT_CAP} assistant messages; "
            "narrow the window for an exact count."
        )
    if events_capped:
        notes.append(
            f"accept/offer events were capped at {_NEXT_ACTIONS_EVENT_CAP}; the counts above are a floor — "
            "narrow the window for an exact count."
        )
    return {
        "window": window,
        "offered": offered,
        "accepted": accepted,
        "edited": edited,
        "acceptance_rate": rate,
        "top_accepted": top,
        "notes": notes,
    }


@router.get("/next-actions")
def next_actions(
    request: Request,
    window: str = Query("7d", description="1d|7d|30d|all"),
    admin: dict = Depends(require_admin),
):
    """Offered / accepted / edited suggested-action chips per source (spec
    2026-09-16 §1.4) — a measurement of whether the chips are any good.

    Postgres-only: the accept signal keys on ``turn_id``, which the frozen
    DuckDB backend does not store, so the typed 501 is the honest answer there
    (and it is raised before the window is even validated, as chat-cost does).
    """
    if not use_pg():
        raise RequiresPostgresBackend("next-action telemetry")
    if window not in _CHAT_COST_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {sorted(_CHAT_COST_WINDOWS)}")
    days = _CHAT_COST_WINDOWS[window]
    since = datetime.now(UTC) - timedelta(days=days) if days else None
    events_since = since or datetime(1970, 1, 1, tzinfo=UTC)
    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None:
        raise HTTPException(status_code=503, detail="chat_unavailable: this instance has no chat repository")
    # Web answers only: the accept endpoint is a web-chat affordance, so a
    # Slack or API answer's chips are offers nobody could have taken.
    contents = repo.assistant_contents_since(since, limit=_NEXT_ACTIONS_CONTENT_CAP, surface="web")
    accepts, a_capped = collect_server_events(
        usage_repo(), "chat.next_action.accept", events_since, max_events=_NEXT_ACTIONS_EVENT_CAP
    )
    offers, o_capped = collect_server_events(
        usage_repo(), "chat.next_action.offer", events_since, max_events=_NEXT_ACTIONS_EVENT_CAP
    )
    body = summarise_next_actions(
        accepts,
        offers,
        contents,
        window=window,
        capped=len(contents) >= _NEXT_ACTIONS_CONTENT_CAP,
        events_capped=a_capped or o_capped,
    )
    if not reads_transcript_derived(admin):
        body["top_accepted"] = [{**row, "text": None} for row in body["top_accepted"]]
        body["notes"].append("The text of accepted suggestions needs the transcript access right.")
    return body


class LlmCostResponse(BaseModel):
    window: str
    by: str
    groups: list[dict[str, Any]]
    totals: dict[str, Any]
    notes: list[str]


@router.get("/llm-cost", response_model=LlmCostResponse)
def llm_cost(
    window: str = Query("7d", description="1d|7d|30d|all"),
    by: str = Query("workload", description="workload|agent|user|model|purpose"),
    admin: dict = Depends(require_admin),
    repo: Any = Depends(_llm_calls_repo),
):
    """Cost of every LLM call this instance made, by workload / agent / user /
    model / purpose — measured on-instance from ``llm_calls`` (priced at
    write time, the rates stored beside each row), so the same figure the
    exported span carries. ``chat-cost`` stays the per-session chat view;
    this is the cross-workload one. Postgres-backed instances only (typed
    501 otherwise, since the repo dependency above is resolved first).
    """
    if window not in _CHAT_COST_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {sorted(_CHAT_COST_WINDOWS)}")
    if by not in _LLM_COST_GROUPS:
        raise HTTPException(status_code=400, detail=f"by must be one of {list(_LLM_COST_GROUPS)}")
    days = _CHAT_COST_WINDOWS[window]
    since = datetime.now(UTC) - timedelta(days=days) if days else None

    groups: list[dict[str, Any]] = []
    totals: dict[str, Any] = {
        k: 0
        for k in (
            "calls",
            "failed_calls",
            "incomplete_calls",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_creation_tokens",
        )
    }
    totals["cost_usd"] = 0.0
    for g in repo.cost_summary(since=since, by=by):
        read_input = g["input_tokens"] + g["cache_read_tokens"] + g["cache_creation_tokens"]
        groups.append(
            {
                **g,
                "cost_usd": round(float(g["cost_usd"]), 6),
                "cached_input_share": round(g["cache_read_tokens"] / read_input, 4) if read_input else None,
            }
        )
        for k in totals:
            totals[k] += g[k] if k != "cost_usd" else float(g[k])
    totals["cost_usd"] = round(totals["cost_usd"], 6)
    read_input = totals["input_tokens"] + totals["cache_read_tokens"] + totals["cache_creation_tokens"]
    totals["cached_input_share"] = round(totals["cache_read_tokens"] / read_input, 4) if read_input else None

    notes = [
        "cost_usd is priced at write time with the rates stored on each row (priced_as); a group whose "
        "priced_models include an unknown model was priced at the default tier.",
        "calls counts only calls that completed; failed_calls and incomplete_calls count the rest, "
        "while tokens and cost_usd cover every call.",
    ]
    if not groups:
        notes.append("No LLM calls recorded in this window.")

    log_safe(
        user_id=admin.get("id"),
        action="usage.llm_cost",
        params={"window": window, "by": by, "group_count": len(groups)},
        result="success",
        client_kind="web",
    )

    return {"window": window, "by": by, "groups": groups, "totals": totals, "notes": notes}


class LlmRouteRow(BaseModel):
    workload: str
    purpose: str | None
    model: str
    cascade_model: str | None
    fallback_models: list[str]
    source: str
    observed_models: list[str]
    calls: int
    ok_calls: int
    cost_usd: float
    format_failures: int
    escalations: int
    escalation_rate: float | None
    fallbacks: int
    fallback_rate: float | None
    cost_per_call_usd: float | None
    cascade_only_cost_per_call_usd: float | None
    max_input_tokens: int
    warnings: list[str]
    provider: str | None = None
    cascade_provider: str | None = None


class LlmProviderStatus(BaseModel):
    provider: str
    models: list[str]
    subprocessor: str
    key_set: bool | None
    host_allowed: bool | None


class LlmRoutesResponse(BaseModel):
    enabled: bool
    window: str
    tiers: dict[str, str]
    routes: list[LlmRouteRow]
    providers: dict[str, LlmProviderStatus] = {}


def provider_statuses(ai: dict) -> dict[str, dict[str, Any]]:
    from connectors.llm.providers import named_providers, provider_status

    return {name: provider_status(provider) for name, provider in sorted(named_providers(ai).items())}


def _provider_warnings(
    workload: str, decision: Any, ai: dict, statuses: dict[str, dict[str, Any]], *, enabled: bool
) -> list[str]:
    from connectors.llm.providers import providers_listing
    from connectors.llm.runtime import RUNTIME_ONLY_PROVIDERS, runtime_enabled

    if not enabled or not statuses:
        return []
    models = (decision.model, decision.cascade_model, *decision.fallback_models)
    listings = [providers_listing(model, ai) for model in models if model]
    if workload in MODEL_ONLY_WORKLOADS:
        return ["provider_not_followed"] if any(listings) else []
    codes = ["provider_ambiguous"] if any(len(listing) > 1 for listing in listings) else []
    fallback_names = [
        listing[0].name
        for listing in (providers_listing(model, ai) for model in decision.fallback_models)
        if len(listing) == 1
    ]
    names = (decision.provider, decision.cascade_provider, *fallback_names)
    for name in dict.fromkeys(n for n in names if n):
        status = statuses.get(name) or {}
        if status.get("key_set") is False:
            codes.append("provider_key_missing")
        if status.get("host_allowed") is False:
            codes.append("provider_host_not_allowed")
        if status.get("provider") in RUNTIME_ONLY_PROVIDERS and not runtime_enabled():
            codes.append("provider_runtime_off")
    return list(dict.fromkeys(codes))


def _string_map(ai: dict, name: str) -> dict[str, str]:
    value = ai.get(name)
    if not isinstance(value, dict):
        return {}
    return {str(k): v.strip() for k, v in value.items() if isinstance(v, str) and v.strip()}


def _split_route_key(key: str) -> tuple[str, str | None]:
    workload, _, purpose = key.partition("/")
    return workload, purpose or None


def _config_warnings(ai: dict) -> dict[str, list[str]]:
    routes = _string_map(ai, "routes")
    cascades = _string_map(ai, "cascades")
    fallbacks = _string_map(ai, "fallbacks")
    tiers = _string_map(ai, "tiers")
    gateway = ai.get("provider") == "openai_compat"
    found: dict[str, list[str]] = {}
    for key in sorted(set(routes) | set(cascades) | set(fallbacks)):
        codes: list[str] = []
        workload = _split_route_key(key)[0]
        targets = [t for t in (routes.get(key), cascades.get(key)) if t] + fallback_targets(fallbacks.get(key))
        if key in cascades and key not in routes:
            codes.append("cascade_without_route")
        if key in fallbacks and key not in routes:
            codes.append("fallback_without_route")
        if gateway and any(tier_of(t) is not None and tier_of(t) not in tiers for t in targets):
            codes.append("tier_unset_on_gateway")
        if workload in CLAUDE_ONLY_WORKLOADS and any(not resolve_target(t, ai).startswith("claude-") for t in targets):
            codes.append("claude_only_non_claude")
        if not route_followed(key):
            codes.append("route_not_followed")
        elif workload in MODEL_ONLY_WORKLOADS:
            if key in cascades:
                codes.append("cascade_not_followed")
            if key in fallbacks:
                codes.append("fallback_not_followed")
        found[key] = codes
    return found


def build_llm_routes(
    stats: list[dict[str, Any]],
    ai: dict,
    *,
    enabled: bool,
    statuses: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    statuses = provider_statuses(ai) if statuses is None else statuses
    by_target: dict[tuple[str, str | None], dict[str, Any]] = {
        (s["workload"], s["purpose"]): {**s, "warnings": []} for s in stats
    }
    seen_workloads = {workload for workload, _ in by_target}
    for key, codes in _config_warnings(ai).items():
        workload, purpose = _split_route_key(key)
        target = (workload, purpose)
        seen = target in by_target if purpose else workload in seen_workloads
        if target not in by_target and (not seen or codes):
            by_target[target] = {
                "workload": workload,
                "purpose": purpose,
                "calls": 0,
                "ok_calls": 0,
                "fallbacks": 0,
                "cost_usd": 0.0,
                "fallback_cost_usd": 0.0,
                "max_input_tokens": 0,
                "format_failures": 0,
                "models": [],
                "by_model": [],
                "warnings": [],
            }
        if not seen:
            by_target[target]["warnings"].append("unseen_purpose")
        if target in by_target:
            by_target[target]["warnings"].extend(codes)

    rows: list[dict[str, Any]] = []
    for (workload, purpose), row in sorted(by_target.items(), key=lambda item: (item[0][0], item[0][1] or "")):
        resolved_purpose = resolver_purpose(workload, purpose)
        legacy_model, default_tier = call_site_defaults(workload, resolved_purpose)
        decision = derived_route(workload, purpose, ai_config=ai, enabled=enabled) or resolve_route(
            workload,
            resolved_purpose,
            ai_config=ai,
            enabled=enabled and follows_routes(workload, purpose),
            legacy_model=legacy_model,
            default_tier=default_tier,
        )
        if workload in MODEL_ONLY_WORKLOADS:
            decision = replace(decision, cascade_model=None, fallback_models=())
        warnings = list(row["warnings"])
        observed = list(row["models"])
        checked = list(dict.fromkeys([decision.model, *observed]))
        unpriced = [m for m in [*checked, decision.cascade_model, *decision.fallback_models] if m]
        if any(not known_model(m) and m not in CURRENT_CLAUDE_MODELS for m in unpriced):
            warnings.append("unknown_model")
        if any((w := context_window(m)) is not None and row["max_input_tokens"] > w for m in checked):
            warnings.append("context_window")
        ok_calls = row["ok_calls"]
        by_model = {m["model"]: m for m in row["by_model"]}
        cascade = decision.cascade_model if decision.cascade_model not in (None, decision.model) else None
        cascade_row = by_model.get(cascade) if cascade is not None else None
        escalations = cascade_row["ok_calls"] - cascade_row["ok_fallback_calls"] if cascade_row else 0
        cost_per_call = round(row["cost_usd"] / ok_calls, 6) if ok_calls else None
        cascade_only = None
        primary = by_model.get(decision.model)
        if (
            cascade is not None
            and ok_calls
            and primary is not None
            and resolve_price_key(cascade, external_rates=True) is not None
        ):
            cascade_spend = cascade_row["cost_usd"] - cascade_row["fallback_cost_usd"] if cascade_row else 0.0
            cascade_only = round(
                (
                    aggregate_cost_usd(
                        model=cascade,
                        input_tokens=primary["ok_input_tokens"],
                        output_tokens=primary["ok_output_tokens"],
                        cache_read_tokens=primary["ok_cache_read_tokens"],
                        cache_creation_tokens=primary["ok_cache_creation_tokens"],
                        external_rates=True,
                    )
                    + cascade_spend
                    + row["fallback_cost_usd"]
                )
                / ok_calls,
                6,
            )
        if cost_per_call is not None and cascade_only is not None and cost_per_call > cascade_only:
            warnings.append("cascade_costs_more")
        warnings.extend(_provider_warnings(workload, decision, ai, statuses, enabled=enabled))
        rows.append(
            {
                "workload": workload,
                "purpose": purpose,
                "model": decision.model,
                "cascade_model": decision.cascade_model,
                "fallback_models": list(decision.fallback_models),
                "source": decision.source,
                "observed_models": observed,
                "calls": row["calls"],
                "ok_calls": ok_calls,
                "cost_usd": round(row["cost_usd"], 6),
                "format_failures": row["format_failures"],
                "escalations": escalations,
                "escalation_rate": round(escalations / ok_calls, 6) if ok_calls else None,
                "fallbacks": row["fallbacks"],
                "fallback_rate": round(row["fallbacks"] / ok_calls, 6) if ok_calls else None,
                "cost_per_call_usd": cost_per_call,
                "cascade_only_cost_per_call_usd": cascade_only,
                "max_input_tokens": row["max_input_tokens"],
                "warnings": warnings,
                "provider": decision.provider,
                "cascade_provider": decision.cascade_provider,
            }
        )
    return rows


@router.get("/llm-routes", response_model=LlmRoutesResponse)
def llm_routes(
    window: str = Query("7d", description="1d|7d|30d|all"),
    admin: dict = Depends(require_admin),
    repo: Any = Depends(_llm_calls_repo),
):
    """Which model each LLM workload and purpose routes to, why, and what it
    cost in the window — the configured route beside the measured calls, with
    a warning for each route that looks wrong. Postgres-backed instances only
    (typed 501 otherwise).
    """
    if not routing_enabled():
        raise HTTPException(status_code=404, detail={"code": "llm_model_routing_disabled", "message": "Not found"})
    if window not in _CHAT_COST_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {sorted(_CHAT_COST_WINDOWS)}")
    days = _CHAT_COST_WINDOWS[window]
    since = datetime.now(UTC) - timedelta(days=days) if days else None

    ai = _load_ai_config_or_none() or {}
    enabled = routing_enabled()
    statuses = provider_statuses(ai)
    rows = build_llm_routes(repo.route_stats(since=since), ai, enabled=enabled, statuses=statuses)

    log_safe(
        user_id=admin.get("id"),
        action="usage.llm_routes",
        params={"window": window, "route_count": len(rows)},
        result="success",
        client_kind="web",
    )

    return {
        "enabled": enabled,
        "window": window,
        "tiers": {tier: resolve_tier(tier, ai) for tier in TIERS},
        "routes": rows,
        "providers": statuses,
    }


_SHADOW_COUNTS = (
    "runs",
    "not_completed",
    "judged",
    "same",
    "both_supported",
    "real_better",
    "shadow_better",
    "neither",
)


def _require_model_routing() -> None:
    if not routing_enabled():
        raise HTTPException(status_code=404, detail={"code": "llm_model_routing_disabled", "message": "Not found"})


_PREVIEW_WINDOWS = ("7d", "30d")


class LlmRoutePreviewResponse(BaseModel):
    key: str
    window: str
    target: str
    target_model: str
    calls: int
    ok_calls: int
    recorded_cost_usd: float
    recorded_cost_per_call_usd: float | None
    estimated_cost_usd: float
    estimated_cost_per_call_usd: float | None
    tokens: dict[str, int]
    cached_input_share: float | None
    no_prompt_cache: bool
    unpriced: bool
    notes: list[str]


def _preview_refusal(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail={"code": code, "message": message})


def _estimated_cost_usd(model: str, mix: dict[str, Any]) -> float:
    from src.observability.llm_record import TOKEN_KINDS

    columns = [*TOKEN_KINDS, *(f"long_prompt_{kind}" for kind in TOKEN_KINDS)]
    synchronous: dict[str, Any] = {column: mix[column] - mix[f"batch_{column}"] for column in columns}
    batched: dict[str, Any] = {column: mix[f"batch_{column}"] for column in columns}
    return aggregate_cost_usd(model=model, **synchronous, external_rates=True) + aggregate_cost_usd(
        model=model, **batched, batch=True, external_rates=True
    )


@router.get("/llm-routes/preview", response_model=LlmRoutePreviewResponse)
def llm_route_preview(
    key: str = Query(..., max_length=200, description="workload or workload/purpose"),
    target: str = Query(..., max_length=200, description="a tier (light, standard, heavy) or a model id"),
    window: str = Query("30d", description="7d|30d"),
    admin: dict = Depends(require_admin),
    _switch: None = Depends(_require_model_routing),
    repo: Any = Depends(_llm_calls_repo),
):
    """What one kind of LLM work would have cost on another model: the last ``window`` of its recorded
    tokens, with their real mix of uncached input, cache writes, cache reads and output, priced at the
    target model's rates. An estimate, never a measurement. Postgres-backed instances only (typed 501
    otherwise), and only while the ``llm_model_routing`` switch is on (404 otherwise).
    """
    from src.observability.llm_context import COMPLETION_PURPOSE, OWNER_ONLY_PURPOSES, WORKLOADS
    from src.observability.llm_record import TOKEN_KINDS

    if window not in _PREVIEW_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {list(_PREVIEW_WINDOWS)}")
    parts = key.split("/")
    if len(parts) > 2 or any(not part.strip() for part in parts):
        raise _preview_refusal("bad_key", "a key is a workload or workload/purpose with non-blank parts")
    workload = parts[0].strip()
    purpose = parts[1].strip() if len(parts) == 2 else None
    if workload not in WORKLOADS:
        raise _preview_refusal("unknown_workload", f"{workload!r} is not a workload an LLM call can be labelled with")
    if not target.strip():
        raise _preview_refusal("empty_target", "a target is a tier or a model id")
    key = route_key(workload, purpose)
    folded_key = route_key(workload, COMPLETION_PURPOSE)
    if purpose in OWNER_ONLY_PURPOSES:
        raise _preview_refusal(
            "owner_only_purpose",
            f"{key} is counted under {folded_key} in every aggregate, so it is not previewed on its own",
        )
    if not route_followed(key):
        if key in RESOLVER_PURPOSES:
            followed = route_key(workload, resolver_purpose(workload, purpose))
            message = f"{key} takes its model from the route for {followed}; preview {followed} instead"
        elif key in DERIVED_CALL_SITES:
            message = f"{key} derives its model from the route of another call and cannot be routed itself"
        else:
            message = f"{key} keeps its own model and ignores routes, so a route change cannot change what it costs"
        raise _preview_refusal("route_not_followed", message)

    ai = _load_ai_config_or_none() or {}
    target_model = resolve_target(target, ai)
    price = resolve_price(target_model, external_rates=True)
    since = datetime.now(UTC) - timedelta(days=_CHAT_COST_WINDOWS[window])
    routed = {**ai, "routes": {**_string_map(ai, "routes"), key: target}}
    moved: list[dict[str, Any]] = []
    left_out: list[dict[str, Any]] = []
    for row in repo.token_mix(workload=workload, since=since, long_prompt_tokens=price.long_prompt_tokens):
        (moved if followed_route_key(workload, row["purpose"], routed) == key else left_out).append(row)
    mix: Counter[str] = Counter()
    for row in moved:
        mix.update({column: value for column, value in row.items() if column != "purpose"})
    tokens = {kind: mix[kind] for kind in TOKEN_KINDS}
    estimated = _estimated_cost_usd(target_model, mix)
    ok_calls = mix["ok_calls"]
    read_input = tokens["input_tokens"] + tokens["cache_read_tokens"] + tokens["cache_creation_tokens"]
    no_prompt_cache = not price.prompt_cache
    unpriced = resolve_price_key(target_model, external_rates=True) is None

    notes = [
        (
            f"An estimate: the last {window} of this work's tokens priced at {target_model}'s rates; "
            "it assumes the same tokens on the new model."
        )
    ]
    if no_prompt_cache:
        notes.append(
            f"{target_model} does not cache prompts, so the cache reads and cache writes are priced as "
            "uncached input; a cheaper list price can still cost more."
        )
    if unpriced:
        notes.append(
            f"{target_model} has no price, so the estimate uses the default price of the most expensive "
            "general model; add it to ai.prices."
        )
    if workload in CLAUDE_ONLY_WORKLOADS and not target_model.startswith("claude-"):
        notes.append(f"{workload} accepts only Claude models, so a route to {target_model} would be refused.")
    if purpose is None and left_out:
        keys = ", ".join(route_key(workload, row["purpose"]) for row in left_out)
        notes.append(f"Leaves out the calls of {keys}, which take their model from elsewhere.")
    folded = [
        route_key(workload, p) for p in sorted(OWNER_ONLY_PURPOSES) if route_key(workload, p) in CALL_SITE_DEFAULTS
    ]
    if purpose is None and folded and not route_followed(folded_key):
        notes.append(
            f"Also leaves out {', '.join(folded)}, because every aggregate counts its calls under {folded_key}."
        )
    borrowed = [row for row in moved if row["purpose"] != purpose]
    if purpose is not None and borrowed:
        keys = ", ".join(route_key(workload, row["purpose"]) for row in borrowed)
        notes.append(f"Also prices the calls of {keys}, which take their model from {key}.")
    if not mix["calls"]:
        notes.append("No LLM calls recorded for this work in the window, so there is nothing to price.")

    log_safe(
        user_id=admin.get("id"),
        action="usage.llm_routes",
        params={"window": window, "workload": workload, "calls": mix["calls"]},
        result="success",
    )

    return {
        "key": key,
        "window": window,
        "target": target,
        "target_model": target_model,
        "calls": mix["calls"],
        "ok_calls": ok_calls,
        "recorded_cost_usd": round(mix["cost_usd"], 6),
        "recorded_cost_per_call_usd": round(mix["cost_usd"] / ok_calls, 6) if ok_calls else None,
        "estimated_cost_usd": round(estimated, 6),
        "estimated_cost_per_call_usd": round(estimated / ok_calls, 6) if ok_calls else None,
        "tokens": tokens,
        "cached_input_share": round(tokens["cache_read_tokens"] / read_input, 4) if read_input else None,
        "no_prompt_cache": no_prompt_cache,
        "unpriced": unpriced,
        "notes": notes,
    }


def _agent_run_shadows_repo() -> Any:
    from src.repositories import agent_run_shadows_repo

    return agent_run_shadows_repo()


def _rounded(value: Any, digits: int, scale: float = 1.0) -> float | None:
    return None if value is None else round(float(value) / scale, digits)


def _agree_share(counts: dict[str, Any]) -> float | None:
    judged = counts["judged"]
    return round((counts["same"] + counts["both_supported"]) / judged, 3) if judged else None


def _shadow_group(row: dict[str, Any]) -> dict[str, Any]:
    counts = {key: int(row[key]) for key in _SHADOW_COUNTS}
    return {
        "arm": row["arm"],
        "reviewer_model": row["reviewer_model"],
        "real_model_calls": row["real_model_calls"],
        **counts,
        "agree_share": _agree_share(counts),
        "real_usd": _rounded(row["real_usd"], 6),
        "shadow_usd": _rounded(row["shadow_usd"], 6),
        "spent_usd": _rounded(row["spent_usd"], 6),
        "real_s": _rounded(row["real_ms"], 1, 1000),
        "shadow_s": _rounded(row["shadow_ms"], 1, 1000),
        "revised_share": _rounded(row["revised_share"], 3),
    }


class ShadowRunsResponse(BaseModel):
    window: str
    groups: list[dict[str, Any]]
    totals: dict[str, Any]
    notes: list[str]


@router.get("/shadow-runs", response_model=ShadowRunsResponse)
def shadow_runs(
    window: str = Query("30d", description="1d|7d|30d|all"),
    admin: dict = Depends(require_admin),
    _switch: None = Depends(_require_model_routing),
    repo: Any = Depends(_agent_run_shadows_repo),
):
    """How shadow runs compared with the real agent runs they repeated, per model setup (``arm`` and the
    ``reviewer_model`` it actually used) and real-run length in model calls (``real_model_calls``): the judge's
    verdicts, ``agree_share`` (``same`` or
    ``both_supported`` as a share of judged runs), the average cost and wall time of the real run against the
    shadow run (judge excluded), what the shadow runs spent with the judge, and the share of revised answers.
    Reads ``agent_run_shadows``: Postgres-backed instances only (typed 501 otherwise), and only while the
    ``llm_model_routing`` switch is on (404 otherwise).
    """
    if window not in _CHAT_COST_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {sorted(_CHAT_COST_WINDOWS)}")
    days = _CHAT_COST_WINDOWS[window]
    since = datetime.now(UTC) - timedelta(days=days) if days else None
    groups = [_shadow_group(row) for row in repo.summary(since=since)]
    totals: dict[str, Any] = {key: sum(group[key] for group in groups) for key in _SHADOW_COUNTS}
    totals["agree_share"] = _agree_share(totals)
    totals["spent_usd"] = round(sum(group["spent_usd"] or 0.0 for group in groups), 6)
    notes = [
        "agree_share counts same and both_supported over judged runs; a run that stopped, failed or could not be "
        "judged counts in runs only.",
        "real_usd is the real run's ledger cost; shadow_usd is the shadow run's executor and review cost without "
        "the judge; spent_usd adds the judge.",
    ]
    if not groups:
        notes.append(
            "No shadow runs in this window. They need agents on the tools runtime and "
            "agent_review.shadow.sample_rate and agent_review.shadow.daily_budget_usd above 0."
        )
    return {"window": window, "groups": groups, "totals": totals, "notes": notes}


@router.get("/llm-calls")
def llm_calls(
    session_id: str | None = Query(None),
    turn_id: str | None = Query(None),
    job_id: str | None = Query(None),
    user_id: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    before: str | None = Query(None, description="ISO timestamp cursor; fetch rows older than this."),
    before_id: str | None = Query(
        None, description="Row-id tiebreaker for `before`; pass the previous page's `next_before_id`."
    ),
    admin: dict = Depends(require_admin),
    repo: Any = Depends(_llm_calls_repo),
):
    """Detail rows for one session/turn/job/user from the ``llm_calls``
    ledger, newest first — the drill-down under ``llm-cost``'s aggregates.

    Requires at least one of ``session_id``/``turn_id``/``job_id``/
    ``user_id`` so this never becomes an unbounded dump of every call the
    instance ever made. ``before``/``before_id`` are the pagination cursor:
    pass the previous page's ``next_before``/``next_before_id`` together to
    fetch the next older page via the composite keyset — rows sharing the
    exact boundary timestamp are never skipped between pages. ``before``
    alone still works (single-column cursor, kept for compatibility).

    Calls made for a person's own memory are listed only to that person, a
    standing instruction's capture call only to that person and to a viewer
    who may read that conversation's transcript; ``llm-cost`` totals include
    them.
    """
    if not any([session_id, turn_id, job_id, user_id]):
        raise HTTPException(status_code=400, detail="one of session_id, turn_id, job_id, user_id is required")
    before_dt = None
    if before:
        try:
            before_dt = datetime.fromisoformat(before.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"invalid before: {before}") from exc

    viewer = audit_viewer_id(admin)
    rows = repo.list_calls(
        session_id=session_id,
        turn_id=turn_id,
        job_id=job_id,
        user_id=user_id,
        limit=limit,
        before=before_dt,
        before_id=before_id,
        viewer_user_id=viewer or None,
        viewer_reads_transcripts=bool(viewer) and can_read_transcripts(viewer),
    )
    next_before = rows[-1]["created_at"] if rows else None
    next_before_id = rows[-1]["id"] if rows else None

    notes = [PERSONAL_CALLS_NOTE]
    if not rows:
        notes.append("No LLM calls recorded for that id — is this instance Postgres-backed? See docs/observability.md.")

    log_safe(
        user_id=admin.get("id"),
        action="usage.llm_calls",
        params={
            "session_id": session_id,
            "turn_id": turn_id,
            "job_id": job_id,
            "user_id": user_id,
            "row_count": len(rows),
        },
        result="success",
        client_kind="web",
    )

    return {"rows": rows, "next_before": next_before, "next_before_id": next_before_id, "notes": notes}


def _web_journeys_repo() -> Any:
    """Resolve the Postgres-only ``web_journey_samples`` repository AS A
    DEPENDENCY — same reasoning as :func:`_llm_calls_repo` above."""
    from src.repositories import web_journeys_repo

    return web_journeys_repo()


_WEB_JOURNEY_WINDOWS = ("1d", "7d", "30d")


@router.get("/web-journeys")
def web_journeys(
    window: str = Query("7d", description="1d|7d|30d"),
    admin: dict = Depends(require_admin),
    repo: Any = Depends(_web_journeys_repo),
):
    """Aggregated p50/p75/p95 (plus mean long-task count, p95 long-task time,
    and p75 layout shift) per client-measured web-chat journey — the server
    side of #2951 phase 1. No per-caller row is ever readable here, only the
    per-journey aggregate the repository computes. Postgres-backed instances
    only (typed 501 otherwise, since the repo dependency above is resolved
    before ``window`` is even validated).
    """
    if window not in _WEB_JOURNEY_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {list(_WEB_JOURNEY_WINDOWS)}")
    since = window_since(window)
    raw = repo.summary(since)

    low_sample = [row["journey"] for row in raw if row["low_sample"]]
    journeys = [{k: v for k, v in row.items() if k != "low_sample"} for row in raw]

    notes = []
    if low_sample:
        notes.append(
            f"{', '.join(sorted(low_sample))}: fewer than 5 samples in this window, so percentiles are "
            "withheld rather than shown on a handful of points."
        )
    if not journeys:
        notes.append("No web-journey samples recorded in this window.")

    log_safe(
        user_id=admin.get("id"),
        action="usage.web_journeys",
        params={"window": window, "journey_count": len(journeys)},
        result="success",
        client_kind="web",
    )

    return {"window": window, "journeys": journeys, "notes": notes}


class WebEventsResponse(BaseModel):
    window: str
    pages: list[dict[str, Any]]
    exits: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    actions: list[dict[str, Any]]
    load: list[dict[str, Any]]
    timeline: list[dict[str, Any]]
    user: dict[str, Any] | None
    notes: list[str]


def _iso_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in row.items()} for row in rows]


@router.get("/web-events", response_model=WebEventsResponse)
def web_events(
    window: str = Query("7d", description="1d|7d|30d"),
    user: str | None = Query(None, description="Email or user id; adds that person's timeline"),
    limit: int = Query(20, ge=1, le=200),
    admin: dict = Depends(require_admin),
    repo: Any = Depends(_web_journeys_repo),
):
    """What people did in the browser: busiest pages, where visits ended, errors,
    actions and page load times, plus one person's timeline when ``user`` is given.
    Postgres-backed instances only (typed 501 otherwise).
    """
    from src.repositories import users_repo

    if window not in _WEB_JOURNEY_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {list(_WEB_JOURNEY_WINDOWS)}")
    since = window_since(window)
    target: dict[str, Any] | None = None
    if user:
        users = users_repo()
        found = users.get_by_id(user) or users.get_by_email_ci(user)
        if not found:
            raise HTTPException(status_code=404, detail=f"No user matches {user!r}.")
        target = {"id": str(found["id"]), "email": found.get("email")}

    summary = repo.events_summary(since, limit)
    timeline = repo.user_timeline(target["id"], since, 200) if target else []
    payload = {key: _iso_rows(rows) for key, rows in summary.items()}
    timeline = _iso_rows(timeline)

    notes = []
    if not any(payload.values()):
        notes.append("No browser events recorded in this window.")

    log_safe(
        user_id=admin.get("id"),
        action="usage.web_events",
        params={
            "window": window,
            "user_id": target["id"] if target else None,
            "counts": {**{k: len(v) for k, v in payload.items()}, "timeline": len(timeline)},
        },
        result="success",
        client_kind="web",
    )

    return {"window": window, **payload, "timeline": timeline, "user": target, "notes": notes}


@router.get("/feedback")
def feedback(
    window: str = Query("7d", description="1d|7d|30d|all"),
    verdict: str | None = Query(None, description="up|down"),
    limit: int = Query(100, ge=1, le=1000),
    admin: dict = Depends(require_admin),
    repo: Any = Depends(_feedback_repo),
):
    """The chat-turn thumbs feedback queue — every ``chat_message_feedback``
    row in the window, newest first, optionally narrowed to one verdict.
    Postgres-backed instances only (typed 501 otherwise).
    """
    if window not in _CHAT_COST_WINDOWS:
        raise HTTPException(status_code=400, detail=f"window must be one of {sorted(_CHAT_COST_WINDOWS)}")
    if verdict is not None and verdict not in ("up", "down"):
        raise HTTPException(status_code=400, detail="verdict must be one of ['up', 'down']")
    days = _CHAT_COST_WINDOWS[window]
    since = datetime.now(UTC) - timedelta(days=days) if days else None

    rows = repo.list_feedback(since=since, verdict=verdict, limit=limit)

    log_safe(
        user_id=admin.get("id"),
        action="usage.feedback_list",
        params={"window": window, "verdict": verdict, "row_count": len(rows)},
        result="success",
        client_kind="web",
    )

    return {"window": window, "verdict": verdict, "rows": rows}
