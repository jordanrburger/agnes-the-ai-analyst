"""Query endpoint — execute SQL against server DuckDB."""

import asyncio
import contextlib
import dataclasses
import functools
import hashlib
import logging
import math
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Literal, NoReturn, TypedDict, cast

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, TypeAdapter, field_validator
from starlette.concurrency import run_in_threadpool

from app.api import app_query_cache
from app.api.access_policy_http import assert_no_empty_policy_mapping
from app.api.spooled_response import SpoolStorageError

# Imported at module level so tests can monkeypatch via
# `app.api.query._bq_dry_run_bytes` without resolving lazy imports inside
# the handler (reaches the patched attribute on each call). Same for
# get_bq_access — sibling module, dep direction doesn't matter (both are
# leaves under app.api).
from app.api.v2_quota import KIND_DAILY_BYTES, QuotaExceededError, _build_quota_tracker
from app.api.v2_scan import _ESTIMATE_QUOTA_REASONS, _bq_dry_run_bytes, refuse_local_copy_in_passthrough
from app.auth.access import is_unrestricted_admin
from app.auth.dependencies import _get_db, get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES, ChannelPrincipal
from app.auth.super_admin import can_read_audit_log, can_read_transcripts, reads_transcript_derived
from app.instance_config import _warn_once, get_instance_brand_short, get_value
from app.serialization import AgnesJSONResponse
from app.services.restricted_tables import policy_restricted_tables
from connectors.bigquery.access import (
    BqAccessError,
    BqQueryTimeout,
    bq_query_parameters_from_policy_params,
    get_bq_access,
    run_bq_query_to_arrow,
    run_bq_query_to_arrow_stream,
)
from connectors.bigquery.labels import job_labels_for
from connectors.internal.access import (
    SHARED_USAGE_TABLE_IDS,
    InternalAccessError,
    InternalQueryBusy,
    execute_internal_query,
    find_internal_refs,
    is_internal_table,
    is_people_table,
    people_scope_revision,
    private_scope_revision,
    withheld_from_sessions,
)
from src import query_inputs
from src.access_policy import (
    PolicyError,
    PolicyIdentityUnresolvable,
    PolicyNameCollision,
    assert_policied_reads_unique,
    assert_unique_output_columns,
    find_registry_row,
    policied_relation,
    rewrite_sql,
    row_scope_payload,
)
from src.access_policy_udf import POLICY_UDF_NAMES
from src.audit_helpers import client_kind_from_user, hash_args, log_safe, with_data_app_slug
from src.db import attach_remote_catalogs, discard_local_views_snapshot, get_analytics_db_readonly, local_view_names
from src.duckdb_sql_lexer import DuckdbLexed, duckdb_lex
from src.googlesql_lexer import googlesql_hidden_spans
from src.orchestrator_security import escape_sql_string_literal
from src.query_deadline import QueryCancellation, arm_query_deadline, cancelled_by, interrupted_reason
from src.query_error_hints import (
    column_not_found_hint,
    missing_table_name,
    unregistered_table_hint,
    without_catalog_suggestion,
)
from src.rbac import _credential_surface, get_accessible_tables, refuse_table, require_table_access
from src.registry_view_name import view_name_for_registry_row
from src.remote_engines import (
    SQL_RESERVED_NAMES,
    TABLE_REF_PREFIX_RE,
    NameReferences,
    mask_backticks,
    name_reference_re,
    qualified_path_re,
    referenced_remote_rows,
    rewrite_bare_names,
)
from src.remote_query import _strip_leading_sql_comments
from src.repositories import (
    audit_repo,
    table_registry_repo,
)
from src.request_memo import request_memo
from src.result_rows import RowCutoff, arrow_rows, cursor_rows, iter_rows, max_result_bytes
from src.semantic.execution_category import CategorizedHTTPException, execution_failure_category
from src.source_access import bq_references
from src.source_access.refusals import SHARED_IDENTITY_HINT, SourceAccessRefusal
from src.sql_error_context import explain
from src.sql_gate.authorization import INTERNAL_EXTRACT_TABLE_MESSAGE, INTERNAL_EXTRACT_TABLES
from src.sql_gate.parse import inspection_scope
from src.sql_ident import quote_ident
from src.sql_length import SqlTooLongError, check_sql_length
from src.sql_masking import find_sql_keyword, strip_trailing_statement_separator, terminate_subquery_body
from src.sql_safe import SQL_EMBEDDED_CATALOG_STATEMENT_RE, SQL_INTROSPECTION_RE
from src.table_registry_read_scope import table_registry_read_scope

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/query", tags=["query"])

# Orchestrator-internal base tables inside each source's ATTACHed
# extract.duckdb catalog. Never part of an analyst's query surface (analysts
# hit the RBAC-filtered master views); a non-admin referencing them leaks
# cross-source schemas + remote-source URLs / token_env names (audit M1).
_INTERNAL_EXTRACT_TABLES = INTERNAL_EXTRACT_TABLES

# ---------------------------------------------------------------------------
# Per-session BQ scan budget (Phase 12.3)
# ---------------------------------------------------------------------------

_DEFAULT_PER_SESSION_BQ_BYTES = 20 * 1024**3  # 20 GiB
_SESSION_BQ_BYTES_TTL_S = 365 * 24 * 3600


def _session_bq_bytes_key(session_id: str) -> str:
    return f"chat-bq-bytes:{session_id}"


def session_bq_bytes(session_id: str) -> int:
    from app.coordination.factory import coordination

    return coordination().incr(_session_bq_bytes_key(session_id), amount=0, ttl_s=_SESSION_BQ_BYTES_TTL_S)


def _maybe_charge_chat_session_bq_budget(request, scan_bytes: int) -> None:
    """If the request was authenticated under a chat-scope JWT (claim stashed
    on ``request.state.chat_session_id`` by ``app.auth.dependencies``), charge
    ``scan_bytes`` against that chat session's per-session BigQuery budget.

    Regular (non-chat) /api/query callers leave ``request.state.chat_session_id``
    unset and silently skip this — they're already capped by the per-user
    daily/concurrent BQ guards in v2_quota.
    """
    session_id = getattr(getattr(request, "state", None), "chat_session_id", None)
    if not session_id:
        return
    cfg = None
    try:
        cfg = request.app.state.chat_config
    except Exception:
        cfg = None
    limit_bytes = cfg.per_session_bq_scan_bytes if cfg is not None else _DEFAULT_PER_SESSION_BQ_BYTES
    accumulate_session_bq_bytes(session_id, scan_bytes, limit_bytes=limit_bytes)


def accumulate_session_bq_bytes(
    session_id: str,
    scan_bytes: int,
    *,
    limit_bytes: int = _DEFAULT_PER_SESSION_BQ_BYTES,
) -> None:
    """Accumulate ``scan_bytes`` for ``session_id`` and raise HTTPException
    (400 / ``bq_budget_exhausted``) if the cumulative total exceeds
    ``limit_bytes``.

    Called from the BQ scan guard after the dry-run resolves ``total_bytes``.
    Integration with the request auth path is deferred to Task 13.1 — that
    task wires ``chat_session_id`` from the JWT into ``request.state`` so the
    execute_query handler can pass it through here.
    """
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        new_total = coordination().incr(
            _session_bq_bytes_key(session_id), amount=scan_bytes, ttl_s=_SESSION_BQ_BYTES_TTL_S
        )
    except CoordinationUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={"reason": "bq_budget_unavailable", "session_id": session_id},
        ) from exc
    if limit_bytes > 0 and new_total > limit_bytes:
        raise HTTPException(
            status_code=400,
            detail={
                "reason": "bq_budget_exhausted",
                "session_id": session_id,
                "scan_bytes_cumulative": new_total,
                "limit_bytes": limit_bytes,
                "suggestion": (
                    "Per-session BigQuery scan budget exhausted. Start a new chat session to reset the quota."
                ),
            },
        )


# Heuristic: did the BQ-side execution of a `bigquery_query()`-rewritten
# query reject the inner SQL because of a **DuckDB-vs-BQ dialect mismatch**
# specifically? We want to fall back ONLY on cases where the same SQL
# would have worked under the legacy DuckDB ATTACH-catalog path —
# DuckDB-only syntax (``::INT`` casts, ``STRPTIME``, COALESCE arity quirks)
# that BQ's parser rejects.
#
# We DO NOT want to fall back on user-data errors that BQ would reject in
# either path (unknown column name, wrong function signature, invalid cast
# of literal user input). For those, the legacy ATTACH path would issue
# the same query and fail the same way — just 50-100× slower. Triggering
# fallback there is a 2× latency tax on every typo (devil's-advocate R1
# finding #2).
#
# Conservative pattern set: only the BQ-emitted ``Syntax error: <detail>``
# (with trailing colon) covers genuine parse-level dialect mismatch.
# ``Unrecognized name`` etc. surface for both bad-user-column AND
# DuckDB-only-name cases — the safe assumption is that user-column-typo
# is the more common case, so we don't fall back. If a deployment
# surfaces a real DuckDB-only-name regression, it's better caught as
# a BinderException with the original SQL in the logs than amplified
# via slow-path retry.
#
# The trailing colon (devil's-advocate R2 finding #3) anchors the match
# against BQ's verbatim error format and avoids false positives where
# the literal substring `Syntax error` appears in a user's SQL string
# literal that DuckDB then echoes back in an unrelated error message
# (e.g. `WHERE log_msg = 'Syntax error in foo'` failing on quota).
_BQ_REWRITE_PARSE_ERROR_PATTERNS = (
    "Syntax error: ",
    "syntax error: ",
)
_REMOTE_ALIAS_RE = re.compile(r"(?<![\w.])(bq|sf|dbx|kbc)\s*\.")


def _looks_like_bq_rewrite_parse_error(exc: BaseException) -> bool:
    """Return True when ``exc`` is the BQ-rejected-inner-SQL flavour we
    want to fall back from. Conservative: matches against the exception
    message text only, no isinstance checks, so it works whether the
    DuckDB BQ extension wrapped the error as BinderException, IOException,
    or a plain Python Exception."""
    msg = str(exc)
    return any(pat in msg for pat in _BQ_REWRITE_PARSE_ERROR_PATTERNS)


# Cap on SQL text written to the application log. Matches the 200-char
# `sql_preview` the audit-log writer already uses, so a query body has one
# consistent exposure limit across both sinks.
_SQL_LOG_PREVIEW_CHARS = 200


def _bq_error_offset(message: str, sql: str) -> int | None:
    """Absolute offset into ``sql`` for a BigQuery ``at [line:col]`` suffix.

    BigQuery reports where it stopped parsing, and for the ROLLUP rejection this
    module logs it is well past any sane preview cap — the motivating message
    ends ``other grouping elements at [1:657]``. Returns ``None`` when the
    message carries no position or the position does not exist in ``sql``, so
    callers fall back to a head preview rather than to a wrong window.

    Both coordinates are 1-based.
    """
    m = re.search(r"\[(\d+):(\d+)\]", message or "")
    if not m:
        return None
    line, col = int(m.group(1)), int(m.group(2))
    raw = sql or ""
    if line < 1 or col < 1:
        return None
    # Walk the RAW string counting only `\n`, rather than `splitlines()` plus
    # one character per break. `splitlines()` gets this wrong twice: it drops
    # the `\r` of a CRLF, so the reconstructed offset under-counts by one per
    # preceding line and the window drifts off the clause BigQuery named; and
    # it also breaks on separators BigQuery does not treat as line ends
    # (`\v`, `\f`, `\x1c`, ` `, …), which would mis-split a query that
    # merely contains one. Real indices into the string the engine parsed are
    # the only thing `around` can be applied to (Devin Review on #1188).
    start = 0
    for _ in range(line - 1):
        nl = raw.find("\n", start)
        if nl == -1:
            return None
        start = nl + 1
    offset = start + (col - 1)
    return offset if offset <= len(raw) else None


def _sql_log_preview(sql: str, *, around: int | None = None) -> str:
    """Truncate SQL for logging. Query literals can carry sensitive values,
    so the log must never become the one place a full query body lands
    unbounded.

    ``around`` centers the window on a character offset the engine complained
    about instead of taking it from the head. Without it, logging a rejected
    query is self-defeating for exactly the case it was added for: BigQuery
    rejected at character 657 and the head-200 preview stops long before the
    clause the operator needs to see. The cap itself is unchanged, so the
    sensitive-value bound this function exists for still holds — the window
    moves, it does not grow.

    Whitespace is collapsed AFTER windowing, never before: ``around`` indexes
    the raw SQL the engine parsed, and collapsing first would shift every offset
    past the first run of whitespace.
    """
    raw = sql or ""
    text = " ".join(raw.split())
    if len(text) <= _SQL_LOG_PREVIEW_CHARS:
        return text
    if around is None:
        return text[:_SQL_LOG_PREVIEW_CHARS] + "... [truncated]"

    half = _SQL_LOG_PREVIEW_CHARS // 2
    start = max(0, min(around - half, max(0, len(raw) - _SQL_LOG_PREVIEW_CHARS)))
    window = " ".join(raw[start : start + _SQL_LOG_PREVIEW_CHARS].split())
    lead = "[truncated] ..." if start > 0 else ""
    tail = "... [truncated]" if start + _SQL_LOG_PREVIEW_CHARS < len(raw) else ""
    return f"{lead}{window}{tail}"


def _hint_for_bq_bad_request(message: str) -> str:
    """Pick the most useful one-line hint for a BigQuery `bad_request`
    error message. The default "column doesn't exist" hint is correct
    for ~half of BQ rejections (`Unrecognized name: foo`,
    `Field foo not found in record`) but actively misleading when BQ
    actually rejected on syntax (`Syntax error: Unexpected keyword
    ROWS at [1:20]` — reserved-keyword alias without quoting,
    extremely common because `rows` / `range` / `groups` / `window`
    are all reserved). Branch on the BQ message to pick the right hint
    rather than always blaming columns."""
    msg = message.lower()
    if "only supports rollup" in msg:
        # DuckDB accepts `GROUP BY a, ROLLUP(b)`; BigQuery requires ROLLUP
        # to be the sole grouping element. Same dialect-divergence class as
        # `::INT` casts, but far more confusing: the query is well-formed
        # DuckDB and runs fine via the ATTACH-catalog path, so the analyst
        # has no reason to suspect their GROUP BY. Only the dry-run (which
        # must reach BQ to price the scan) rejects it.
        #
        # Deliberately does NOT suggest `GROUP BY ROLLUP(a, b)`: that is a
        # DIFFERENT query (it adds a grand-total row). GROUPING SETS is the
        # faithful translation.
        return (
            "BigQuery requires ROLLUP to be the only element in a GROUP BY, "
            "and this query combines it with other grouping elements. DuckDB "
            "allows that mix, so SQL that runs locally is rejected here. "
            "Rewrite the GROUP BY as an explicit GROUPING SETS list: "
            "GROUP BY country, ROLLUP(brand) becomes GROUP BY GROUPING SETS "
            "((country, brand), (country)). Note that GROUP BY "
            "ROLLUP(country, brand) is NOT the same query: it adds a "
            "grand-total row."
        )
    if "unexpected keyword" in msg or "syntax error" in msg:
        # Plain text — this string is surfaced as JSON `hint:` and printed
        # verbatim by the CLI. No markdown rendering, so avoid backtick
        # quoting around BQ-style backtick identifiers (`\\\`` escape in
        # a Python source literal renders the backslashes literally to
        # the analyst — exactly the misleading shape this hint tries to
        # fix).
        return (
            "BigQuery rejected this on SQL syntax. Most often this is a "
            "reserved-keyword identifier used unquoted — e.g. "
            "SELECT COUNT(*) AS rows fails because 'rows' is reserved. "
            "Either rename the alias to a non-reserved word (AS row_count) "
            "or backtick-quote it BQ-style (AS `rows` with literal "
            "backticks around the identifier). For other syntax errors, "
            "see the 'underlying' field below — it carries BigQuery's own "
            "diagnostic with the error position."
        )
    if "unrecognized name" in msg or "not found inside" in msg or "field name" in msg:
        return (
            "BigQuery rejected this because a column referenced in "
            "WHERE/SELECT/etc doesn't exist on the table. Verify with "
            "`agnes schema <id>`."
        )
    if "table not found" in msg or "not found:" in msg:
        return (
            "BigQuery rejected this because the table reference doesn't "
            "exist. Use a registered table id from `agnes catalog`, or "
            "write a full backtick path like `` `<project>.<dataset>.<table>` ``."
        )
    return (
        "BigQuery rejected this query during cost estimation. See the "
        "`underlying` field for BigQuery's own diagnostic; common causes "
        "are missing columns (verify with `agnes schema <id>`), "
        "reserved-keyword aliases, or unregistered table paths."
    )


# Issue #160 §4.3.1 — direct `bq.<dataset>.<source_table>` references in user
# SQL. Catalog token accepts both `bq` (the unquoted DuckDB-style name) and
# `"bq"` (quoted identifier). DuckDB resolves both to the same ATTACHed
# catalog, so the security-boundary regex must accept both — Phase 3 review
# caught the quoted variant as an RBAC + cost-cap bypass.
# Lookahead `(?=\W|$)` works where `\b` doesn't (after a closing quote).
# Negative lookbehind `(?<![\w.])` rejects `other_bq.x.y`, `my_bq.ds.tbl`,
# and `x.bq.y.z` so the regex doesn't fire on column qualifiers or
# look-alike-prefixed identifiers.
BQ_PATH = re.compile(
    r'(?<![\w.])(?:"bq"|bq)\s*\.\s*("[^"]+"|\w+)\s*\.\s*("[^"]+"|\w+)(?=\W|$)',
    re.IGNORECASE,
)

# Snowflake direct path guard. Snowflake is a DuckDB community extension,
# so the query runs locally, but a qualified `sf."schema"."table"` bypasses
# the master-view RBAC layer and must be registry-gated like `bq.*`.
SF_PATH = qualified_path_re("sf")

# Keboola direct path guard (#1492). Every Keboola sync writes a
# `_remote_attach` row aliased `kbc`, re-ATTACHed onto the read-only analytics
# connection with the *instance* storage token — so an ungated
# `kbc."bucket"."table"` read reaches whatever that token can see, which is
# typically wider than any single analyst's grants.
KBC_PATH = qualified_path_re("kbc")


# Issue #201 — full backtick BQ path `<project>.<dataset>.<table>` in user
# SQL. Used by the registry-gating pass and (via `_mask_backticks`) to keep
# bare-name regexes from firing inside backtick-quoted segments.
_BACKTICK_FULL_PATH = re.compile(r"`([^.`]+)\.([^.`]+)\.([^.`]+)`")

# `_mask_backticks` / `_name_reference_re` now live in `src/remote_engines.py`
# so every engine's registry gate asks the same question with the same regex.
# Aliased rather than renamed at ~40 call sites: the local names carry a lot of
# reviewed history in this module's comments.
_mask_backticks = mask_backticks


def _local_extract_catalogs(conn) -> set[str]:
    """Attached local extract catalogs (per-source ``extract.duckdb`` files).

    Each source is ATTACHed as its own catalog named after the source
    (``src/db.py``). These are file-backed ``duckdb`` attachments, so the
    default catalog (where the analyst-facing master views live) and the
    remote-extension catalogs (type ``bigquery``/``keboola``) fall outside this
    set.

    That exclusion is only safe for a prefix that has a gate of its own, and
    every remote-extension prefix now has one: ``bq`` (``_bq_guardrail_inputs``),
    ``sf`` (``_sf_guardrail_inputs``), ``dbx``
    (``connectors.databricks.remote.guardrail_inputs``) and ``kbc``
    (``_kbc_guardrail_inputs``, #1492 — an earlier version of this docstring
    recorded the kbc gap).

    Scoped honestly: those guards run on the two raw-SQL entry points that
    reach this connection through ``/api/query`` and
    ``run_remote_select_to_arrow`` (``/api/v2/scan``). ``POST /api/query/hybrid``
    (``app/api/query_hybrid.py``) executes admin-supplied SQL on the same
    connection via ``RemoteQueryEngine`` and calls NONE of them — pre-existing
    and equally true of ``bq``/``sf``, and admin-only (``Depends(require_admin)``),
    so it is a consistency gap rather than a privilege boundary; adding the
    guards there needs a decision about the endpoint's own registered-BQ
    sub-query contract, so it is deliberately not made here.
    """
    try:
        default = conn.execute("SELECT current_database()").fetchone()[0]
        rows = conn.execute("SELECT database_name, type FROM duckdb_databases()").fetchall()
    except duckdb.InterruptException:
        raise
    except Exception:
        logger.warning("RBAC catalog gate: could not enumerate attached catalogs", exc_info=True)
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "catalog_gate_unavailable",
                "hint": f"{get_instance_brand_short()} could not verify which data sources this query may reference; retry the query.",
            },
        ) from None
    reserved = {default, "system", "temp", "memory"}
    return {name for (name, typ) in rows if typ == "duckdb" and name not in reserved}


def _assert_no_ungranted_catalog_ref(sql_lower_masked: str, conn) -> None:
    """403 if user SQL references a local extract catalog by qualified path.

    Non-admins reach their granted data through the *unqualified* master views
    in the default catalog; a catalog-qualified reference like
    ``<source>.main."<name>"`` bypasses the master-view-name denylist and reads
    an un-granted source's rows directly (audit #868). The legitimate analyst
    surface never needs to name a source catalog, so any such reference is
    denied.
    """
    for cat in _local_extract_catalogs(conn):
        # `src.` or `"src".` (optionally quoted) immediately followed by a `.`
        # qualifier. The `(?<![\w."])` lookbehind avoids matching mid-identifier
        # or inside a longer already-qualified path segment.
        if re.search(r'(?<![\w."])"?' + re.escape(cat.lower()) + r'"?\s*\.', sql_lower_masked):
            raise HTTPException(
                status_code=403,
                detail=(
                    "query references an un-granted source catalog directly; "
                    "use the granted table name (unqualified) instead"
                ),
            )


def _identity_for_audit(user) -> tuple:
    """``(user_id, email)`` for audit-log rows / BQ-quota-key bookkeeping
    only — NEVER for an authorization decision (see the admin-check note in
    ``_bq_guardrail_inputs``, which deliberately does not use this helper).

    A restricted principal (agent-session, V1d) is a frozen
    dataclass with no ``.get`` and no single caller identity of its own: an
    ``AgentPrincipal`` reports its owner (the request legitimately runs on
    the owner's behalf, just intersection-narrowed — same call
    ``app.marketplace_server.packager._diag_identity`` makes for
    ``/marketplace/info``); a ``DataAppViewerPrincipal`` reports its VIEWER
    (a hosted app querying as whoever is looking at it — the owner would be
    the wrong name on the row). Mirrors
    ``src.audit_helpers.identity_for_audit``.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        from src.audit_helpers import _channel_mentioner

        named = _channel_mentioner(user)
        if named is not None:
            return named
        return (
            getattr(user, "viewer_user_id", None)
            or getattr(user, "owner_user_id", None)
            or getattr(user, "actor_user_id", None),
            getattr(user, "viewer_email", None) or getattr(user, "owner_email", None),
        )
    return user.get("id"), user.get("email")


def _quota_key(user) -> str:
    from app.auth.scoring_identity import is_scoring_caller
    from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL

    if is_scoring_caller(user):
        return BRAIN_SCORE_RUNNER_USER_EMAIL
    audit_uid, audit_email = _identity_for_audit(user)
    return audit_email or audit_uid or "anon"


def _extra_deny(layer: str, sql: str, check) -> None:
    try:
        check()
    except (HTTPException, SourceAccessRefusal) as exc:
        digest = hashlib.sha256(sql.encode("utf-8", "surrogatepass")).hexdigest()[:16]
        logger.warning("sql_gate_disagreement layer=%s sql_sha256=%s status=%s", layer, digest, exc.status_code)
        raise


def _raise_forbidden(detail) -> NoReturn:
    raise HTTPException(status_code=403, detail=detail)


_name_reference_re = name_reference_re


def _bigquery_name_reading(sql_lower: str):
    names = _table_reference_names(sql_lower)
    if names is None:
        return NameReferences(_mask_backticks(sql_lower)).__contains__
    return names.__contains__


def _table_reference_names(sql_lower: str) -> frozenset[str] | None:
    from src.source_access.catalog_names import table_position_entries
    from src.sql_gate import Refusal
    from src.sql_gate.parse import parse_sql
    from src.sql_length import max_inspected_sql_bytes
    from src.sql_masking import mask_engine_sql

    parsed = parse_sql(sql_lower, max_bytes=max_inspected_sql_bytes())
    if not isinstance(parsed, Refusal):
        return frozenset(r.name.lower() for r in parsed.relations)
    try:
        entries = table_position_entries(sql_lower)
    except Exception:
        return None
    if not entries:
        return None
    scopes = _googlesql_cte_scopes(mask_engine_sql(sql_lower, dialect="bigquery", mask_identifiers=False))
    masked = _mask_backticks(sql_lower)
    names: set[str] = set()
    for offset, end, parts in entries:
        name = parts[-1].lower()
        if len(parts) == 1 and any(
            visible_from < offset <= block_end for visible_from, block_end in scopes.get(name, ())
        ):
            continue
        occurrences = _name_reference_re(name).finditer(sql_lower, offset, end)
        if not any(masked[m.start() : m.end()] == name for m in occurrences):
            continue
        names.add(name)
    return frozenset(names)


def _googlesql_cte_scopes(masked: str) -> dict[str, list[tuple[int, int]]]:
    structure = _mask_backticks(masked)
    closing, enclosing = _paren_structure(structure)
    recursive = _GOOGLESQL_RECURSIVE.search(masked) is not None
    scopes: dict[str, list[tuple[int, int]]] = {}
    for match in _GOOGLESQL_CTE.finditer(masked):
        body_end = closing.get(match.end() - 1)
        if body_end is None:
            continue
        block_open = enclosing[match.start()]
        block_end = len(structure) if block_open is None else closing.get(block_open, len(structure))
        visible_from = match.start() if recursive else body_end
        scopes.setdefault(match.group(2).lower(), []).append((visible_from, block_end))
    return scopes


def _paren_structure(text: str) -> tuple[dict[int, int], list[int | None]]:
    closing: dict[int, int] = {}
    enclosing: list[int | None] = [None] * len(text)
    stack: list[int] = []
    for index, char in enumerate(text):
        enclosing[index] = stack[-1] if stack else None
        if char == "(":
            stack.append(index)
        elif char == ")" and stack:
            closing[stack.pop()] = index
    return closing, enclosing


def _relation_names_test(parsed):
    return frozenset(r.name.lower() for r in parsed.relations).__contains__


def _unscoped_reference_test(sql_lower: str, gate_references):
    from src.sql_gate.parse import all_base_table_names
    from src.sql_length import max_inspected_sql_bytes

    names = all_base_table_names(sql_lower, max_bytes=max_inspected_sql_bytes())
    if names is None:
        return gate_references
    return lambda name: name in names or gate_references(name)


def _refuse_materialized_bigquery_reference(sql_lower: str, user, references) -> None:
    _extra_deny("materialized_bq", sql_lower, lambda: _materialized_bigquery_check(user, references))


def _materialized_bigquery_check(user, references) -> None:
    from src.source_access import modes
    from src.source_access.refusals import is_materialized_bigquery, materialized_bigquery_refusal

    rows = [r for r in table_registry_repo().list_all() if is_materialized_bigquery(r)]
    if not rows:
        return
    referenced = [
        (row, key) for row in rows for key in (row.get("id"), row.get("name")) if key and references(str(key).lower())
    ]
    if not referenced:
        return
    from src.source_access.stored_results import materialized_withheld

    resolver = modes.ModeResolver()
    for row, key in referenced:
        if resolver.is_protected(row) or materialized_withheld(row, resolver=resolver):
            raise materialized_bigquery_refusal(user, table=str(row.get("id") or key))


def _bigquery_rows_in(referenced: list) -> list[dict]:
    from src.source_access.modes import is_bigquery_row

    rows: dict[str, dict] = {}
    for row in referenced:
        if is_bigquery_row(row):
            rows.setdefault(str(row.get("id")), row)
    return list(rows.values())


def _assert_service_bigquery_statement(user, inner_sql: str | None) -> None:
    bq_references.assert_service_statement(user, get_bq_access(), inner_sql or "")


def _assert_service_bigquery_rows(user, rows: list[dict], bq=None) -> None:
    if rows:
        bq_references.assert_service_rows_admissible(user, rows, bq=bq or get_bq_access())


def _bigquery_enforcement_of(rows: list[dict], user) -> str | None:
    from src.source_access import modes
    from src.source_access.refusals import mixed_enforcement_refusal

    resolver = modes.ModeResolver()
    kind = resolver.classify(rows)
    if kind == "mixed":
        names = {str(r.get("id")): str(r.get("name") or r.get("id")) for r in rows}
        raise mixed_enforcement_refusal(
            user,
            passthrough=[names[str(r.get("id"))] for r in rows if resolver.is_passthrough(r)],
            service=[names[str(r.get("id"))] for r in rows if not resolver.is_passthrough(r)],
        )
    return kind


def _ungranted_passthrough_view_names(registry_rows, allowed_ids: set) -> set[str]:
    from src.source_access.modes import ModeResolver, is_bigquery_row

    resolver = ModeResolver()
    return {
        view_name_for_registry_row(r)
        for r in registry_rows
        if r.get("name") and r.get("id") not in allowed_ids and is_bigquery_row(r) and resolver.is_protected(r)
    }


def _ungranted_bigquery_names_read_unqualified(sql_lower: str, registry_rows, allowed_ids: set) -> list[str]:
    from src.source_access.modes import is_bigquery_row
    from src.sql_gate import Refusal
    from src.sql_gate.parse import parse_sql
    from src.sql_length import max_inspected_sql_bytes

    ungranted = {
        view_name_for_registry_row(r).lower(): view_name_for_registry_row(r)
        for r in registry_rows
        if r.get("name")
        and r.get("id") not in allowed_ids
        and is_bigquery_row(r)
        and (r.get("query_mode") or "") == "remote"
    }
    if not ungranted:
        return []
    parsed = parse_sql(sql_lower, max_bytes=max_inspected_sql_bytes())
    if isinstance(parsed, Refusal):
        unqualified = _bigquery_dialect_unqualified_names(sql_lower, parsed)
    else:
        unqualified = {r.name for r in parsed.relations if not r.catalog and not r.schema}
    return sorted({ungranted[name] for name in unqualified if name in ungranted})


def _bigquery_dialect_unqualified_names(sql_lower: str, duckdb_refusal) -> set[str]:
    from src.source_access.catalog_names import table_position_names
    from src.sql_gate import refusal_to_http

    try:
        names = table_position_names(sql_lower)
    except Exception as exc:
        raise refusal_to_http(duckdb_refusal) from exc
    if not names:
        raise refusal_to_http(duckdb_refusal)
    unqualified = {parts[0].lower() for parts in names if len(parts) == 1}
    return unqualified - _googlesql_cte_names(sql_lower)


_GOOGLESQL_RECURSIVE = re.compile(r"\bwith\s+recursive\b", re.IGNORECASE)
_GOOGLESQL_CTE = re.compile(r"(?:\bwith\b|,)\s*(`?)([a-z_][a-z0-9_]*)\1\s+as\s*\(", re.IGNORECASE)


def _googlesql_cte_names(sql: str) -> set[str]:
    from src.sql_masking import mask_engine_sql

    masked = mask_engine_sql(sql, dialect="bigquery", mask_identifiers=False)
    if _GOOGLESQL_RECURSIVE.search(masked):
        return set()
    return {m.group(2).lower() for m in _GOOGLESQL_CTE.finditer(masked)}


def _enforce_non_admin_sql_rbac(
    analytics, sql_lower: str, allowed, references, user=None, *, input_names: frozenset[str] = frozenset()
) -> None:
    """Non-admin SQL RBAC deny checks shared by ``/api/query`` (``execute_query``)
    and the snapshot ``run_remote_select_to_arrow`` path — previously duplicated
    verbatim in both.

    ``allowed`` is ``get_accessible_tables(user, conn)``; ``None`` means admin →
    no checks. Three layers:

      (a) #868 — block catalog-qualified refs into un-granted local extract
          catalogs (``<source>.main.x``);
      (b) master-view-name denylist — default-catalog views not covered by a
          granted registry row;
      (c) M1 — internal extract metadata tables
          (``_meta``/``_remote_attach``/``_remote_links``); kept as
          defense-in-depth, now subsumed by (a) when the catalog is attached.

    The ``_bq_guardrail_inputs`` remote-row gate stays in each caller (it also
    computes the dry-run set used downstream).
    """
    if allowed is None:  # admin — sees all
        return
    from src.rbac import deny_table

    references = _unscoped_reference_test(sql_lower, references)

    # Layer (a)'s regex scans raw text, so it must run over a copy with
    # string/dollar-quoted literals and comments blanked first — otherwise a
    # literal or comment merely CONTAINING a catalog name (`SELECT
    # 'keboola.com' AS x`) 403s as if it referenced the catalog (#1394).
    # `_mask_sql_for_guard` leaves quoted IDENTIFIERS visible (a genuine
    # catalog-qualified reference), so that evasion stays caught. Backtick
    # masking (BQ full-path noise, issue #201) runs AFTER — not before — so a
    # stray backtick inside an already-blanked string literal can't desync it.
    sql_lower_masked = _mask_backticks(_mask_sql_for_guard(sql_lower, mask_comments=True))

    # (a) #868 catalog gate
    _extra_deny("catalog_ref", sql_lower, lambda: _assert_no_ungranted_catalog_ref(sql_lower_masked, analytics))

    # (b) master-view-name denylist. `allowed` carries registry IDs
    # (resource_grants.resource_id); DuckDB master views are named by registry
    # display `name`, so map name->id to compare apples to apples (avoids the
    # over-deny when id != name — Devin Review iter #5 on PR #168).
    all_views = local_view_names(analytics)
    discard_local_views_snapshot(analytics)
    allowed_ids = set(allowed)
    registry_rows = table_registry_repo().list_all()
    allowed_view_names = {
        view_name_for_registry_row(r) for r in registry_rows if r.get("name") and r.get("id") in allowed_ids
    }
    denied_views = {
        view
        for view in (all_views | _ungranted_passthrough_view_names(registry_rows, allowed_ids)) - allowed_view_names
        if view.lower() not in input_names
    }

    def view_names() -> None:
        for table in denied_views:
            if references(table.lower()):
                not_ready = _collection_table_not_ready(user, None, table)
                if not_ready is not None:
                    raise HTTPException(status_code=400, detail=not_ready)
                raise deny_table(user, table, surface="query")

    _extra_deny("view_names", sql_lower, view_names)

    def bigquery_rows() -> None:
        unqualified = _ungranted_bigquery_names_read_unqualified(sql_lower, registry_rows, allowed_ids)
        for table in sorted(set(unqualified) - allowed_view_names):
            raise deny_table(user, table, surface="query")

    _extra_deny("bigquery_rows", sql_lower, bigquery_rows)

    # (c) internal extract metadata tables (audit M1) — see
    # _assert_no_ungranted_catalog_ref for why base tables slip the view denylist.
    def extract_metadata() -> None:
        for internal in _INTERNAL_EXTRACT_TABLES:
            if references(internal):
                raise HTTPException(status_code=403, detail=INTERNAL_EXTRACT_TABLE_MESSAGE)

    _extra_deny("extract_metadata", sql_lower, extract_metadata)


def _refuse_large_keboola_remote_scan(sql: str, allowed, analytics) -> None:
    from app.keboola_remote_scan import scan_refusal

    try:
        default_catalog = str(analytics.execute("SELECT current_database()").fetchone()[0]).lower()
    except Exception:  # noqa: BLE001
        default_catalog = "analytics"
    detail = scan_refusal(sql, table_registry_repo().list_by_source("keboola"), allowed, default_catalog)
    if detail is not None:
        raise HTTPException(status_code=400, detail=detail)


def _default_remote_query_cap_bytes() -> int:
    """5 GiB default cap on /api/query BQ-touching scans. Configurable via
    `data_source.bigquery.bq_max_scan_bytes` in /admin/server-config —
    sits next to `max_bytes_per_materialize` for visual symmetry.
    """
    raw = get_value("data_source", "bigquery", "bq_max_scan_bytes", default=5_368_709_120)
    try:
        return int(raw) if raw is not None else 5_368_709_120
    except (TypeError, ValueError):
        return 5_368_709_120


DEFAULT_MAX_QUERY_ROWS = 1_000_000


def _default_max_query_rows() -> int:
    try:
        return max(1, int(os.environ.get("AGNES_MAX_QUERY_ROWS", str(DEFAULT_MAX_QUERY_ROWS))))
    except ValueError:
        return DEFAULT_MAX_QUERY_ROWS


def _max_query_rows() -> int:
    configured = get_value("query", "max_rows")
    if type(configured) is int and configured > 0:
        return configured
    if configured is not None:
        _warn_once(
            "query.max_rows",
            "query.max_rows must be a positive integer. Using AGNES_MAX_QUERY_ROWS or the built-in default.",
        )
    return _default_max_query_rows()


class QueryRequest(BaseModel):
    sql: str
    limit: int = 1000
    dry_run: bool = False

    @field_validator("limit")
    @classmethod
    def _normalize_limit(cls, v: int) -> int:
        return v if v > 0 else 1000


QueryTruncatedReason = Literal["limit", "row_ceiling", "size_cap"]


class _TruncationFields(TypedDict):
    truncated: bool
    truncated_reason: QueryTruncatedReason | None
    truncated_limit: int | None


def _query_truncation(
    cutoff: RowCutoff | None, requested_limit: int, row_ceiling: int, bytes_cap: int
) -> _TruncationFields:
    if cutoff == "bytes":
        return {"truncated": True, "truncated_reason": "size_cap", "truncated_limit": bytes_cap}
    if cutoff == "rows":
        reason: QueryTruncatedReason = "row_ceiling" if row_ceiling <= requested_limit else "limit"
        return {"truncated": True, "truncated_reason": reason, "truncated_limit": min(requested_limit, row_ceiling)}
    return {"truncated": False, "truncated_reason": None, "truncated_limit": None}


class QueryResponse(BaseModel):
    columns: list
    rows: list
    row_count: int
    truncated: bool = False
    truncated_reason: QueryTruncatedReason | None = None
    truncated_limit: int | None = None
    # BigQuery dry-run scan estimate (bytes) for `query_mode='remote'`
    # queries; ``None`` for local DuckDB queries (no BQ tables involved).
    bytes_scanned: int | None = None
    bytes_scanned_basis: str | None = None
    # Task 11 (§10): disclosure envelope when this result read through one
    # or more access-policied tables -- ``{"policied_tables": [id, ...],
    # "note": str}``, built by ``row_scope_payload``. ``None`` when no table
    # this query touched carries a policy, or the caller is the admin
    # bypass (§12) -- either way the result is the raw table, so there is
    # nothing to disclose. "Silent partial scope is forbidden"
    # (command-ux.md) applies to row filtering as much as to source scope.
    row_scope: dict | None = None
    # Soft-enforce semantic advisory: present only when the caller's readable
    # semantic layer has something to say about this statement (an
    # error-severity constraint violation, or a used metric with no
    # expression for the engine that ran it). ``None`` when the query is
    # clean, when the caller can read no model, or when the check itself
    # failed -- see ``app/api/semantic_models.py::semantic_validation_for_
    # query``. Advisory by product decision: it never blocks, never changes
    # the status code, and never alters a row.
    semantic_validation: dict | None = None


class QueryDryRunResponse(BaseModel):
    """What ``POST /api/query`` answers when ``dry_run`` is true.

    The statement went through every check a real run applies and nothing was
    executed. ``engine`` is where a real run would execute it.
    ``estimated_bytes`` is BigQuery's dry-run estimate and is ``null``
    elsewhere, with ``estimated_bytes_note`` saying why.
    ``would_exceed_scan_cap`` is the verdict of the same scan cap a real run
    enforces, reported here instead of refused so the estimate stays readable.
    ``rewritten_sql`` is the statement as it would be sent to the engine,
    without the row-limit wrapper; it is omitted, with
    ``rewritten_sql_withheld`` naming the reason, whenever a table the
    statement touches carries an access policy.
    """

    dry_run: Literal[True] = True
    engine: Literal["duckdb", "bigquery", "databricks"]
    estimated_bytes: int | None = None
    estimated_bytes_note: str | None = None
    scan_cap_bytes: int | None = None
    would_exceed_scan_cap: bool | None = None
    scan_cap_suggestion: str | None = None
    rewritten_sql: str | None = None
    rewritten_sql_withheld: str | None = None
    row_scope: dict | None = None


def _principal_audit_fields(user) -> dict[str, object]:
    if isinstance(user, ChannelPrincipal):
        return {"principal": {"kind": type(user).__name__}}
    if not isinstance(user, PRINCIPAL_TYPES):
        return {}
    return {
        "principal": {
            "kind": type(user).__name__,
            "session_id": getattr(user, "session_id", None) or getattr(user, "chat_session_id", None),
            **{
                field: getattr(user, field, None)
                for field in ("agent_id", "owner_user_id", "caller_user_id", "viewer_user_id")
            },
        }
    }


def _internal_query_sql_hash(sql: str, *, dry_run: bool) -> str:
    if dry_run:
        return hash_args(sql)
    return hashlib.sha256(sql.encode("utf-8", "surrogatepass")).hexdigest()


def _execute_internal_statement(
    request: "QueryRequest",
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    t0: float,
    internal_refs: list[str],
    *,
    timeout_s: float | None = None,
    plan_only: bool = False,
    registered: list[dict] | None = None,
    registered_source=None,
) -> tuple[list[str], list[tuple], _TruncationFields, bool, dict | None]:
    from src.db import _get_state_dir

    system_db_path = str(_get_state_dir() / "system.duckdb")
    filter_user = user
    # A Principal has no .get("id") — treat co-session / agent-session as non-admin
    # for internal row-level filter. build_filter_clause expects a dict
    # so pass a shim when user is a principal (mirrors v2_sample.py:131-137).
    # The shim id "session.none" passes the safe-identifier regex but never
    # matches a real user_id; the email local-part "session.none" similarly
    # passes the username regex but matches no real session. Together the
    # filter yields zero rows for every internal table — correct behaviour
    # (co-sessions should not see any single user's internal rows).
    is_admin = is_unrestricted_admin(user, conn)
    scoped_refs = _scoped_internal_refs(user, conn, internal_refs)
    shared_refs = [ref for ref in internal_refs if internal_rows_shared(user, ref, conn)]
    if isinstance(user, PRINCIPAL_TYPES):
        filter_user = {"id": "session.none", "email": "session.none@internal"}

    def _refused(
        refusal: str, detail: str, *, error: str | None = None, status_code: int = 400, headers: dict | None = None
    ) -> HTTPException:
        params: dict[str, object] = {
            "sql_hash": _internal_query_sql_hash(request.sql or "", dry_run=plan_only),
            "internal_tables": internal_refs,
            **_registered_audit_fields(registered),
            "is_admin": is_admin,
            "refusal": refusal,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            **_principal_audit_fields(user),
        }
        if error is not None:
            params["error"] = error
        if plan_only:
            params["engine"] = "duckdb"
            first_table = _first_table_from_sql(request.sql)
            resource = f"table:{first_table}" if first_table else "adhoc"
        else:
            resource = _internal_audit_resource(internal_refs, registered)
        log_safe(
            user_id=_identity_for_audit(user)[0],
            action=_audit_action(plan_only, "query.internal"),
            resource=resource[:256],
            params=params,
            result=f"error.{status_code}",
            client_kind=client_kind_from_user(user),
        )
        return HTTPException(status_code=status_code, detail=detail, headers=headers)

    row_ceiling = _max_query_rows()
    row_limit = min(request.limit, row_ceiling)
    result_bytes_cap = max_result_bytes()
    try:
        columns, rows, cutoff = execute_internal_query(
            system_db_path=system_db_path,
            user=filter_user,
            is_admin=is_admin,
            sql=request.sql,
            limit=row_limit,
            timeout_s=timeout_s,
            max_bytes=result_bytes_cap,
            unscoped_tables=frozenset(internal_refs).difference(scoped_refs, shared_refs),
            shared_tables=frozenset(shared_refs),
            withhold_transcript_derived=internal_transcript_derived_withheld(user, conn),
            withhold_transcript_columns=not reads_transcript_derived(user, conn),
            reads_transcripts=internal_reads_transcripts(user, conn),
            plan_only=plan_only,
            registered_tables=tuple(view_name_for_registry_row(row) for row in registered or ()),
            registered_source=registered_source,
        )
    except InternalAccessError as exc:
        raise _refused("internal_access", f"Internal query rejected: {exc}") from exc
    except InternalQueryBusy as exc:
        raise _refused(
            "internal_busy",
            f"Internal query rejected: {exc}",
            status_code=429,
            headers={"Retry-After": str(exc.retry_after_s)},
        ) from exc
    except duckdb.InterruptException as exc:
        interrupted = f"Query error: {interrupted_reason()}"
        raise _refused("interrupted", interrupted, error=interrupted) from exc
    except duckdb.Error as exc:
        raise _refused("duckdb_error", f"DuckDB error: {without_catalog_suggestion(str(exc))}") from exc
    people_refs = [ref for ref in internal_refs if is_people_table(ref)]
    truncation = _query_truncation(cutoff, request.limit, row_ceiling, result_bytes_cap)
    return columns, rows, truncation, is_admin, _internal_row_scope(scoped_refs, shared_refs, people_refs)


def _run_internal_query(
    request: "QueryRequest",
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    t0: float,
    internal_refs: list[str],
    *,
    timeout_s: float | None = None,
    registered: list[dict] | None = None,
    registered_source=None,
) -> "QueryResponse":
    """Execute a SELECT against system.duckdb under per-request RBAC views.

    Builds a fresh read-only connection, materialises one TEMP VIEW per
    referenced internal table with the appropriate row filter, runs the
    user SQL, and writes an audit row. Errors are converted to 400 with
    a hint that points at ``agnes catalog`` for the registered ids.
    """
    columns, rows, truncation, is_admin, row_scope = _execute_internal_statement(
        request,
        user,
        conn,
        t0,
        internal_refs,
        timeout_s=timeout_s,
        registered=registered,
        registered_source=registered_source,
    )
    audit_user_id, _audit_email = _identity_for_audit(user)
    serializable = [
        [str(v) if v is not None and not isinstance(v, (int, float, bool, str)) else v for v in row] for row in rows
    ]
    params: dict[str, object] = {
        "sql_hash": _internal_query_sql_hash(request.sql or "", dry_run=False),
        "internal_tables": internal_refs,
        **_registered_audit_fields(registered),
        "is_admin": is_admin,
        "rows_returned": len(serializable),
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }
    params.update(_principal_audit_fields(user))
    log_safe(
        user_id=audit_user_id,
        action="query.internal",
        resource=_internal_audit_resource(internal_refs, registered)[:256],
        params=with_data_app_slug(params, user),
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return QueryResponse(
        columns=columns,
        rows=serializable,
        row_count=len(serializable),
        row_scope=row_scope,
        **truncation,
    )


def _registered_audit_fields(registered: list[dict] | None) -> dict[str, object]:
    return {"registered_tables": [str(row["id"]) for row in registered]} if registered else {}


def _internal_audit_resource(internal_refs: list[str], registered: list[dict] | None) -> str:
    return "table:" + ",".join([*internal_refs, *(str(row["id"]) for row in registered or ())])


AUDIT_LOG_TABLE_ID = "agnes_audit"


def internal_rows_unscoped(user, table_id: str, conn) -> bool:
    if table_id in SHARED_USAGE_TABLE_IDS:
        return False
    if table_id == AUDIT_LOG_TABLE_ID:
        return (
            isinstance(user, dict)
            and not isinstance(user, PRINCIPAL_TYPES)
            and _credential_surface(user) == "all"
            and can_read_audit_log(user["id"], conn)
        )
    return is_unrestricted_admin(user, conn)


def internal_rows_shared(user, table_id: str, conn) -> bool:
    return table_id in SHARED_USAGE_TABLE_IDS and _usage_visible_to(user)


def internal_transcript_derived_withheld(user, conn) -> bool:
    return is_unrestricted_admin(user, conn) and not can_read_transcripts(user["id"], conn)


def internal_reads_transcripts(user, conn) -> bool:
    return is_unrestricted_admin(user, conn) and can_read_transcripts(user["id"], conn)


def internal_scope_revision(user, table_id: str, conn) -> str:
    from app.auth.view_as import active_target_user_id
    from src.source_access.principal import is_view_as, read_actor

    viewed = read_actor(user) is not None or (isinstance(user, dict) and active_target_user_id() == user.get("id"))
    facts = {
        "unscoped": internal_rows_unscoped(user, table_id, conn),
        "shared": internal_rows_shared(user, table_id, conn),
        "withheld": internal_transcript_derived_withheld(user, conn),
        "derived": reads_transcript_derived(user, conn),
        "transcripts": internal_reads_transcripts(user, conn),
        "view_as": viewed and is_view_as(user),
    }
    revision = "internal:" + ",".join(name for name, held in facts.items() if held)
    scopes = (("people", people_scope_revision(table_id)), ("private", private_scope_revision(table_id)))
    return revision + "".join(f";{name}:{value}" for name, value in scopes if value)


def _usage_visible_to(user) -> bool:
    from connectors.internal.registry import usage_visible_to_everyone
    from src.service_accounts import is_service_account, is_system_identity

    return (
        isinstance(user, dict)
        and not isinstance(user, PRINCIPAL_TYPES)
        and bool(user.get("id"))
        and not is_service_account(user)
        and not is_system_identity(user)
        and usage_visible_to_everyone()
    )


def _scoped_internal_refs(user, conn, internal_refs: list[str]) -> list[str]:
    return [
        ref
        for ref in internal_refs
        if not is_people_table(ref)
        and not internal_rows_unscoped(user, ref, conn)
        and not internal_rows_shared(user, ref, conn)
    ]


def _internal_row_scope(
    internal_refs: list[str], shared_refs: list[str] | None = None, people_refs: list[str] | None = None
) -> dict | None:
    ids = list(dict.fromkeys(internal_refs))
    shared = list(dict.fromkeys(shared_refs or []))
    people = list(dict.fromkeys(people_refs or []))
    notes = []
    if ids:
        names = ", ".join(f"'{i}'" for i in ids)
        notes.append(f"rows in {names} are limited to your own rows — this is your slice, not the whole table")
    if shared:
        names = ", ".join(f"'{i}'" for i in shared)
        notes.append(f"rows in {names} leave out what comes from sessions other people marked private")
    if people:
        names = ", ".join(f"'{i}'" for i in people)
        notes.append(f"rows in {names} cover the people the People page shows, everyone's alike")
    if not notes:
        return None
    return {"policied_tables": ids + shared + people, "note": "; ".join(notes)}


# Functions that take `FROM` as an *argument separator* rather than a clause
# keyword: `EXTRACT(YEAR FROM ts)`, `SUBSTRING(s FROM 2)`, `TRIM(… FROM s)`.
# The identifier following that FROM is a column, not a table.
_FROM_AS_ARGUMENT_FUNCS = frozenset(
    {
        "extract",
        "substring",
        "substr",
        "trim",
        "overlay",
        "position",
    }
)

# One dotted-path segment: bare, double-quoted, or backticked. A backticked
# segment may itself contain dots, since a whole quoted FQN is a single token.
_SQL_IDENT_SEGMENT = r'(?:"[^"]+"|`[^`]+`|[A-Za-z_][\w$-]*)'
_SQL_IDENT_PATH = re.compile(
    rf"\b(?:from|join)\s+({_SQL_IDENT_SEGMENT}(?:\s*\.\s*{_SQL_IDENT_SEGMENT})*)",
    re.IGNORECASE,
)


class _UnterminatedSqlLiteralError(ValueError):
    """A quoted span (string literal, quoted identifier, dollar-quoted
    string) or a block comment never closed before end-of-string.

    DuckDB itself refuses every one of these shapes as a parser error
    (`unterminated quoted string` / `unterminated quoted identifier` /
    `unterminated dollar-quoted string` / `unterminated /* comment` —
    verified empirically against 1.5.2), so a query built like this can
    never actually execute. Silently treating "everything after the opening
    delimiter is inside it" would still be wrong for a GUARD, though: it
    would mask whatever real SQL happens to follow the truncated token —
    hiding it from a security check that runs BEFORE DuckDB ever sees the
    statement, on the strength of "DuckDB would reject it anyway" alone.
    Guard call sites (`_mask_sql_for_guard`) turn this into a 400 instead —
    fail closed. The non-security caller (`_mask_sql_noise`, best-effort
    audit-tagging only, never gates access) keeps the old permissive
    "run to end of string" behaviour so a malformed query never crashes
    telemetry.
    """


def _hidden_offsets(spans, size: int, *, mask_literals: bool, mask_comments: bool) -> bytearray:
    hidden = bytearray(size)
    for span in spans:
        if (span.kind == "literal" and mask_literals) or (span.kind == "comment" and mask_comments):
            hidden[span.start : span.end] = b"\x01" * (span.end - span.start)
    return hidden


class _AmbiguousSqlQuotingError(ValueError):
    pass


def _assert_sql_within_length_cap(*statements: str | None) -> None:
    try:
        for statement in statements:
            check_sql_length(statement)
    except SqlTooLongError as exc:
        raise HTTPException(
            status_code=413,
            detail={
                "error": "sql_too_long",
                "message": f"Refused: {exc}. Shorten the statement or ask an admin to raise query.max_sql_bytes.",
                "sql_bytes": exc.size,
                "max_sql_bytes": exc.limit,
            },
        ) from None


def _masked_text(
    lexed: DuckdbLexed, *, mask_literals: bool, mask_comments: bool, mask_identifiers: bool = False
) -> str:
    pieces: list[str] = []
    copied = 0
    for span in lexed.spans:
        if (
            (span.kind == "literal" and mask_literals)
            or (span.kind == "comment" and mask_comments)
            or (span.kind == "identifier" and mask_identifiers)
        ):
            pieces.append(lexed.text[copied : span.start])
            pieces.append(" " * (span.end - span.start))
            copied = span.end
    pieces.append(lexed.text[copied:])
    return "".join(pieces)


def _googlesql_reading_agrees(sql: str) -> bool:
    duckdb_hidden = [(span.start, span.end) for span in duckdb_lex(sql).spans if span.kind != "identifier"]
    if not duckdb_hidden:
        return True
    google_hidden = googlesql_hidden_spans(sql)
    g = 0
    for start, end in duckdb_hidden:
        while g < len(google_hidden) and google_hidden[g][1] <= start:
            g += 1
        if g == len(google_hidden) or google_hidden[g][0] > start or google_hidden[g][1] < end:
            return False
    return True


def _assert_googlesql_reading_agrees(sql: str) -> None:
    if _googlesql_reading_agrees(sql):
        return
    raise HTTPException(
        status_code=400,
        detail={
            "reason": "bq_sql_read_differently",
            "message": (
                "Refused: this statement runs on BigQuery, and BigQuery would read a string or comment in it "
                f"differently than {get_instance_brand_short()}'s access checks do (backslash escapes, `#` comments, double-quoted "
                "strings, triple quotes and nested block comments differ between the two)."
            ),
            "hint": (
                "Remove backslashes from string literals, use `--` instead of `#` for comments, and do not "
                "nest `/* */` comments or put quote and comment markers inside one another."
            ),
        },
    )


def _scan_and_mask_sql(
    sql: str,
    *,
    mask_comments: bool,
    strict: bool,
    mask_literals: bool = True,
    mask_identifiers: bool = False,
) -> str:
    if strict:
        _assert_sql_within_length_cap(sql)
    lexed = duckdb_lex(sql)
    if strict:
        for span in lexed.spans:
            if not span.closed:
                raise _UnterminatedSqlLiteralError(span.unterminated_message)
    if strict and "`" in sql:
        hidden = _hidden_offsets(lexed.spans, len(sql), mask_literals=mask_literals, mask_comments=mask_comments)
        backtick_hidden = _hidden_offsets(
            duckdb_lex(sql, backtick_identifiers=True).spans,
            len(sql),
            mask_literals=mask_literals,
            mask_comments=mask_comments,
        )
        if backtick_hidden != hidden:
            raise _AmbiguousSqlQuotingError(
                "backticks enclose a quote or comment marker, which DuckDB and backtick-quoting engines "
                "read differently"
            )
    return _masked_text(
        lexed, mask_literals=mask_literals, mask_comments=mask_comments, mask_identifiers=mask_identifiers
    )


def _mask_sql_noise(sql: str) -> str:
    """Blank string literals and comments, preserving length and offsets.

    Paren counting and the FROM/JOIN scan must not see brackets or keywords
    that live inside quoted values or comments — `SELECT 'extract(' AS tag,
    x FROM orders` used to read that literal `(` as a function-argument list
    and drop the genuine `FROM orders` (Devin Review on #1121). Double-quoted
    spans are identifiers, not literals, so they are skipped over intact:
    their contents stay matchable as part of a table path, and a quote inside
    them can't open a phantom literal.

    Thin, non-strict wrapper over ``_scan_and_mask_sql`` — this caller is
    best-effort audit tagging, not a security guard, so an unterminated span
    degrades to "mask to end of string" instead of raising (see
    ``_UnterminatedSqlLiteralError``).
    """
    return _scan_and_mask_sql(sql, mask_comments=True, strict=False)


def _mask_sql_for_guard(sql: str, *, mask_comments: bool) -> str:
    """The masking every raw-text SQL guard in this module runs input
    through — shared by ``_assert_select_only``'s keyword blocklist scan
    (#1513) and ``_assert_no_ungranted_catalog_ref`` (#1394's layer (a),
    reached via ``_enforce_non_admin_sql_rbac``), so the masking logic
    exists exactly once rather than hand-copied per guard (this module's
    recurring drift class — see e.g. the pre-#201 backtick-masking
    duplication this file used to carry).

    Both guards previously scanned RAW SQL text, so a string literal or
    comment merely CONTAINING a registered catalog name (#1394) or a
    DML/DDL-shaped English word (#1513, e.g. ``'load failed'``) was refused
    as if it were the real thing. Masking string/dollar-quoted literals
    before either guard's own regex/substring scan fixes both — a value is
    never SQL syntax.

    They disagree on ``mask_comments``, which is why this takes it as a
    parameter instead of hard-coding a choice:

    * #1394's catalog gate treats a comment the same as a literal — inert
      text DuckDB never executes, so a catalog name inside one is noise, not
      a real reference. ``mask_comments=True``.
    * #1513's keyword blocklist deliberately keeps comments SCANNED — the
      blocklist substring scan is the ONLY boundary for DML/DDL keywords (no
      parser backs it the way the file-table-source and
      SQL-string-table-function checks do), so a comment must not be able to
      smuggle one past it (pinned by
      ``test_blocked_keyword_in_leading_comment_still_blocked``).
      ``mask_comments=False``.

    Quoted identifiers (``"..."``) are NEVER masked, in either
    mode. For the catalog gate this
    is the whole point: ``"keboola"."x"`` is a genuine catalog-qualified
    reference (pinned by ``test_quoted_catalog_qualified_ref_is_403``), not
    data, and masking it would trade a false-positive bug for a real bypass.
    One consequence worth being explicit about: an alias like
    ``AS "keboola.com"`` (a dot INSIDE one quoted segment, not a path of two
    quoted segments) still 403s after this fix, same as before it — fixing
    that would require keying the catalog gate off parsed table references
    instead of a text scan at all (the issue's alternate suggested fix), a
    larger change than "mask what's actually data" this PR intentionally
    does not make. Failing closed on that residual case is the safe
    direction for a security guard to be wrong in.

    Raises ``HTTPException(400)`` instead of letting an unterminated quoted
    span or comment silently swallow whatever real SQL follows it — see
    ``_UnterminatedSqlLiteralError``.
    """
    try:
        return _scan_and_mask_sql(sql, mask_comments=mask_comments, strict=True)
    except (_UnterminatedSqlLiteralError, _AmbiguousSqlQuotingError) as exc:
        raise HTTPException(status_code=400, detail=f"Malformed SQL: {exc}") from None


def _mask_comments_for_path_scan(sql: str) -> str:
    """Blank comments, keep literals — the masking the qualified-path guards
    (``bq``/``sf``/``kbc``) scan through.

    DuckDB treats a comment as insignificant whitespace, so
    ``SELECT * FROM kbc/*x*/."bucket"."table"`` parses and reaches the ATTACHed
    catalog — while ``qualified_path_re`` only matches literal whitespace
    between segments and saw nothing. That gap let a caller read an
    unregistered/ungranted table through the instance-wide connector token,
    which is precisely what those guards exist to refuse.

    Literals stay VISIBLE here, unlike ``_mask_sql_for_guard``: a path-shaped
    string literal (``WHERE c = 'bq.unreg.tbl'``) is a documented, deliberate
    false positive that these guards strict-deny rather than risk a bypass —
    masking it would trade a comment evasion for a literal one.

    Offsets and length are preserved, and quoted identifiers are never
    touched, so a match's groups still carry the real bucket/table names.
    """
    try:
        return _scan_and_mask_sql(sql, mask_comments=True, strict=True, mask_literals=False)
    except (_UnterminatedSqlLiteralError, _AmbiguousSqlQuotingError) as exc:
        raise HTTPException(status_code=400, detail=f"Malformed SQL: {exc}") from None


def _enclosing_calls(masked: str, positions: list) -> dict:
    """Map each position to the name of the function call enclosing it.

    ONE left-to-right pass with a paren stack, instead of walking left from
    every match: the old per-match walk plus a tail slice made labelling cost
    grow with the square of the query length, so one oversized query could
    tie up a worker far beyond the query itself (Devin Review on #1121).
    """
    result: dict = {}
    stack: list = []
    pending = sorted(positions)
    p = 0
    for i, ch in enumerate(masked):
        while p < len(pending) and pending[p] <= i:
            result[pending[p]] = stack[-1] if stack else None
            p += 1
        if ch == "(":
            end = i
            while end > 0 and masked[end - 1].isspace():
                end -= 1
            start = end
            while start > 0 and (masked[start - 1].isalnum() or masked[start - 1] == "_"):
                start -= 1
            stack.append(masked[start:end].lower() or None)
        elif ch == ")":
            if stack:
                stack.pop()
    while p < len(pending):
        result[pending[p]] = stack[-1] if stack else None
        p += 1
    return result


def _next_nonspace(s: str, idx: int) -> str:
    """First non-space character at/after ``idx`` — without copying the tail."""
    n = len(s)
    while idx < n and s[idx].isspace():
        idx += 1
    return s[idx] if idx < n else ""


def _normalize_table_path(raw: str) -> str | None:
    """Reduce a matched identifier path to the table id used for tagging.

    Quotes are stripped per segment and the segments are re-joined with dots,
    so the recorded id keeps the WHOLE path the query named
    (`project.dataset.table`, `bq.dataset.table`, `schema.table`).

    Keeping only the tail segment was ambiguous in both directions, and the
    id is the group-by key of the top-tables ranking:

    * two physically different tables that share a name
      (`proj_a.ds1.orders`, `proj_b.ds2.orders`) aggregated into one row, and
      that row could read as `registered` merely because an unrelated
      registry id happened to be `orders`;
    * a registry-gated `bq."dataset"."table"` reduced to a bare `table`,
      which usually matches no registry id, so a legitimately gated query
      rendered as `unregistered`.

    Mapping a path onto the registry id it refers to is the aggregation's job
    (``_registry_identity_keys`` in ``src/repositories/usage.py``), which can
    do it *without* first discarding what the query actually referenced.
    """
    parts: list[str] = []
    for segment in re.findall(_SQL_IDENT_SEGMENT, raw):
        inner = segment.strip('`"')
        parts.extend(piece for piece in inner.split(".") if piece)
    if not parts:
        return None
    return ".".join(parts)


def _first_table_from_sql(sql: str) -> str | None:
    """Extract the first table reference after FROM or JOIN, for audit tagging.

    Regex-based and still best-effort, but the result is the group-by key of
    the query-telemetry top-tables ranking, so a non-table identifier does not
    merely pollute one audit row — it surfaces on a dashboard as usage of a
    table that does not exist. Two classes are therefore filtered out
    rather than tolerated:

    * `FROM` used as a function argument separator (`EXTRACT(… FROM col)`),
      which would otherwise tag the *column*;
    * table-valued functions (`FROM UNNEST([…])`), which are inline values.

    A qualified path is recorded in full (see `_normalize_table_path`); the
    aggregation resolves it to a registry id when one owns that path.

    Returns None when no table reference is found.
    """
    if not sql:
        return None
    # Scan the masked text so a FROM inside a literal or comment is not a
    # match at all, then read the identifier back out of the ORIGINAL sql
    # (masking preserves offsets, and identifier spans are never masked).
    masked = _mask_sql_noise(sql)
    matches = list(_SQL_IDENT_PATH.finditer(masked))
    if not matches:
        return None
    enclosing = _enclosing_calls(masked, [m.start() for m in matches])
    for match in matches:
        if enclosing.get(match.start()) in _FROM_AS_ARGUMENT_FUNCS:
            continue
        if _next_nonspace(masked, match.end()) == "(":
            # `FROM unnest(...)` / `FROM generate_series(...)`: a function
            # call producing inline rows, not a relation.
            continue
        table = _normalize_table_path(sql[match.start(1) : match.end(1)])
        if table:
            # Lowercase: registry ids are lowercased at registration, so
            # `from Orders` must not tag `table:Orders` and then read as
            # unregistered (and group apart) — Devin Review on #1121.
            return table.lower()[:200]
    return None


# SQL keywords / functions rejected on every user-submitted query path. Shared
# by `execute_query` (the /api/query handler) and `run_remote_select_to_arrow`
# (the snapshot `from_query` materialize path) so the two surfaces can never
# drift on what counts as a safe single-SELECT.
#
# Grouped into REASON CLASSES (#2424 follow-up, 2026-09-09 production
# finding): a caller who tripped ANY of these used to get back the one
# generic "Only single SELECT queries are allowed" string — false for every
# class below except the last, and useless for recovery. The reported case:
# `SELECT column_name, data_type FROM information_schema.columns WHERE
# table_name IN (...)  ORDER BY ...` IS a single SELECT; the caller had no
# way to learn it was refused for touching a blocked catalog view, not for
# being multi-statement or non-SELECT. `_assert_select_only` below raises
# the MATCHED CLASS's own message — naming the class already implied by the
# caller's own statement, never the rest of the blocklist.
_BLOCKED_DML_DDL_KEYWORDS: frozenset[str] = frozenset(
    {
        "drop",
        "delete",
        "insert",
        "update",
        "alter",
        "create",
        "copy",
        "attach",
        "detach",
        "load",
        "install",
        "export",
        "import",
        "pragma",
        "call",
    }
)
_DML_DDL_MESSAGE = (
    "Only read-only SELECT/WITH statements are allowed; this statement "
    "contains a data-modification, DDL, or administrative keyword (e.g. "
    "DROP, CREATE, INSERT, ATTACH, PRAGMA). Query registered views by name "
    "instead."
)

# File-reading / file-writing / remote-query-execution functions, plus a
# literal quoted path — DuckDB resolves a quoted string in table position as
# a file-replacement scan with no function call at all (see
# `_has_file_table_source` below for the precise sqlglot-based version of
# this same check; these substring tokens are the fast first-pass reject).
_BLOCKED_FILE_ACCESS_TOKENS: tuple[str, ...] = (
    "read_csv",
    "read_json",
    "read_parquet",
    "read_text",
    "write_csv",
    "write_parquet",
    "read_blob",
    "read_ndjson",
    "parquet_scan",
    "parquet_metadata",
    "parquet_schema",
    "json_scan",
    "csv_scan",
    "query_table",
    "iceberg_scan",
    "delta_scan",
    # #160: bigquery_query() bypasses the registry / RBAC entirely
    # (it runs an arbitrary BQ jobs API call against any reachable
    # dataset). Wrap views created by the BQ extractor use it inside
    # CREATE VIEW bodies, but those run via DuckDB's view resolution at
    # query time — user-submitted SQL never contains the function name.
    "bigquery_query",
    "glob(",
    "list_files",
    "'/",
    '"/',
    # Relative path traversal
    "'../",
    '"../',
)
_FILE_ACCESS_MESSAGE = (
    "File-access and remote-query functions (read_csv, read_parquet, "
    "write_parquet, bigquery_query, …) and literal file paths are not "
    "allowed in a query; query registered views by name instead."
)

# URL / remote-storage scheme literals — reachable inside a SQL comment
# (never masked, so a hidden keyword can't be smuggled through one either)
# even when no blocked function name is present.
_BLOCKED_URL_SCHEME_TOKENS: tuple[str, ...] = (
    "http://",
    "https://",
    "s3://",
    "gcs://",
)
_URL_SCHEME_MESSAGE = (
    "URL and remote-storage scheme references (http://, https://, s3://, "
    "gcs://) are not allowed in a query; query registered views by name "
    "instead."
)

# DuckDB/SQLite catalog & metadata views — leak schema info regardless of
# RBAC. `SELECT sql FROM sqlite_master` returns every view's full CREATE VIEW
# body — which for the orchestrator's master views is `... AS SELECT * FROM
# read_parquet('/data/extracts/...')`, disclosing absolute on-disk parquet
# paths; `duckdb_external_file_cache` leaks the same paths directly; the rest
# expose table/column/schema names a caller's RBAC would otherwise filter.
_BLOCKED_CATALOG_METADATA_TOKENS: tuple[str, ...] = (
    "information_schema",
    "duckdb_tables",
    "duckdb_columns",
    "duckdb_databases",
    "duckdb_settings",
    "duckdb_functions",
    "duckdb_views",
    "duckdb_indexes",
    "duckdb_schemas",
    # DuckDB's SQLite-compat catalog view aliases (sqlite_master /
    # sqlite_schema / sqlite_temp_master / sqlite_temp_schema all resolve).
    "sqlite_master",
    "sqlite_schema",
    "sqlite_temp_master",
    "sqlite_temp_schema",
    "duckdb_external_file_cache",
    "pragma_table_info",
    "pragma_storage_info",
)
_CATALOG_METADATA_MESSAGE = (
    "Catalog/metadata views and functions (information_schema, duckdb_*, "
    "pragma_*, pg_catalog/pg_*, sqlite_*, current_setting, getvariable, "
    "which_secret) are not allowed — they disclose server paths, settings, "
    "secrets and schema details regardless of access "
    "rules. Use the `schema` tool (or `agnes schema <table>`) to inspect a "
    "table's columns, and `catalog` (or `agnes catalog`) to list what's "
    "registered."
)

# A genuine second statement — the ONE class for which "Only single SELECT
# queries are allowed" is actually true, so it keeps that wording. Checked
# FIRST below: a statement carrying both a `;` and, say, a DROP after it is
# reported as multi-statement, since that is the more fundamental problem.
_BLOCKED_MULTI_STATEMENT_TOKENS: tuple[str, ...] = (";",)
_MULTI_STATEMENT_MESSAGE = (
    "Only single SELECT queries are allowed; this statement contains more than one (a `;` outside of a string literal)."
)

# Checked in this order — a statement matching more than one class (rare) is
# reported under whichever comes first here.
_BLOCKED_TOKEN_CLASSES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (_MULTI_STATEMENT_MESSAGE, _BLOCKED_MULTI_STATEMENT_TOKENS),
    (_FILE_ACCESS_MESSAGE, _BLOCKED_FILE_ACCESS_TOKENS),
    (_URL_SCHEME_MESSAGE, _BLOCKED_URL_SCHEME_TOKENS),
    (_CATALOG_METADATA_MESSAGE, _BLOCKED_CATALOG_METADATA_TOKENS),
)

# Flat view of every token across all classes above — `query_table` and
# `bigquery_query` (referenced from `_SQL_STRING_TABLE_FUNCTIONS` below) are
# still "on `_BLOCKED_SQL_TOKENS`" in that sense, and this is kept as the one
# list a future audit can diff against DuckDB's own function catalog without
# needing to care which class a token belongs to.
_BLOCKED_SQL_TOKENS: tuple[str, ...] = tuple(sorted(_BLOCKED_DML_DDL_KEYWORDS)) + tuple(
    token for _, tokens in _BLOCKED_TOKEN_CLASSES for token in tokens
)


def _blocked_token_message(masked_body: str, keyword_body: str, *, scan_statement_separator: bool = True) -> str | None:
    """The reason-class message for the first blocked token found in
    ``masked_body``, or ``None`` if none match.

    Naming the CLASS — never the full blocklist, and never more of it than
    the one class the caller's own statement already triggered — is what
    turns "Only single SELECT queries are allowed" (false for every class
    but the last) into an actionable refusal.

    ``scan_statement_separator=False`` drops the multi-statement (``;``)
    class from the sweep, for a caller that checks ``;`` itself over a
    comments-MASKED copy — see ``_STATEMENT_SEPARATOR_TOKEN``. Every other
    class stays scanned with comments visible either way."""
    if scan_statement_separator and any(token in masked_body for token in _BLOCKED_MULTI_STATEMENT_TOKENS):
        return _MULTI_STATEMENT_MESSAGE
    if find_sql_keyword(keyword_body, _BLOCKED_DML_DDL_KEYWORDS):
        return _DML_DDL_MESSAGE
    for message, tokens in _BLOCKED_TOKEN_CLASSES:
        if tokens is _BLOCKED_MULTI_STATEMENT_TOKENS:
            continue
        if any(token in masked_body for token in tokens):
            return message
        if tokens is _BLOCKED_CATALOG_METADATA_TOKENS and SQL_INTROSPECTION_RE.search(masked_body):
            return message
    return None


# The one token on the list above that must NOT be scanned inside comments.
# Everything else stays scanned there on purpose (see `_assert_select_only`) —
# the blocklist is the only boundary for DML/DDL keywords, so `-- drop this
# table` has to keep failing. A `;` is different in kind: it is not a keyword a
# comment could smuggle past a parser, it is a statement TERMINATOR, and inside
# a comment DuckDB never terminates anything. Refusing it turned a routine
# generated/dbt-style header (`-- generated by tool; do not edit`) into
# "Only single SELECT queries are allowed".
_STATEMENT_SEPARATOR_TOKEN = ";"


# Security audit F8: DuckDB resolves a quoted string in table position as a
# file to scan (a "replacement scan"), so ``SELECT * FROM 'data/extracts/…'``
# reads a file with NO ``read_parquet()`` call and slips past the function
# denylist above. The existing ``'/`` / ``'../`` tokens only catch absolute or
# dot-dot paths — a bare relative path like ``'data/…parquet'`` has neither.
#
# We detect file table sources by inspecting TABLE SOURCES precisely via
# sqlglot: a real table/view is a SQL identifier (optionally schema-qualified)
# and never contains a path separator, glob metacharacter, or data-file
# extension, whereas a DuckDB replacement scan (``FROM 'file.parquet'`` — direct,
# comma-list, or glob) parses as a Table whose NAME carries exactly those.
# Inspecting names — not arbitrary literals — is what makes this precise: a
# legitimate value literal in SELECT/WHERE position (``WHERE f = 'report.csv'``),
# or a functional ``FROM`` such as ``TRIM(' ' FROM x)`` / ``EXTRACT(day FROM
# ts)``, is never a Table and so is not flagged. The external-access boundary on
# the analytics connection stays ON because local views need ``read_parquet`` —
# this parse-level guard is the file-access boundary.
_FILE_TABLE_EXTS = frozenset({"parquet", "parq", "csv", "tsv", "json", "ndjson", "arrow", "duckdb", "xlsx"})

# Fallback ONLY for when sqlglot cannot parse the SQL at all: a quoted string
# literal directly after ``FROM`` / ``JOIN``. This is deliberately not used on
# parseable SQL because it over-matches functional FROM clauses like
# ``TRIM(' ' FROM 'abc')`` — sqlglot models those correctly, so the primary
# path never sees the false positive; an unparseable query is almost certainly
# invalid anyway, so a conservative reject there is acceptable.
_FROM_JOIN_RE = re.compile(r"\b(?:from|join)")


def _has_from_string_literal(sql: str) -> bool:
    """Equivalent to ``bool(_FROM_STRING_LITERAL_RE.search(sql.lower()))`` (the
    pattern this replaced), but linear."""
    lowered = sql.lower()
    n = len(lowered)
    for m in _FROM_JOIN_RE.finditer(lowered):
        i = m.end()
        while i < n and lowered[i].isspace():
            i += 1
        while i < n and lowered[i] == "(":
            i += 1
        while i < n and lowered[i].isspace():
            i += 1
        if i < n and lowered[i] == "'":
            return True
    return False


def _name_looks_like_file(name: str) -> bool:
    if not name:
        return False
    if any(c in name for c in "/\\*?"):
        return True
    return "." in name and name.rsplit(".", 1)[-1].lower() in _FILE_TABLE_EXTS


_NOT_PARSED = object()


def _duckdb_statements(sql: str) -> list | None:
    try:
        import sqlglot

        return sqlglot.parse(sql, read="duckdb")
    except Exception:
        return None


def _has_file_table_source(sql: str, statements: Any = _NOT_PARSED) -> bool:
    """True if any FROM/JOIN table source is a file path (a DuckDB replacement
    scan), inspected precisely via sqlglot. This is the PRIMARY and only F8
    check on parseable SQL — it covers the direct ``FROM 'file'``, comma-list
    (``FROM v, 'file'``), and glob forms uniformly, without the false positives
    a position regex has on functional FROM clauses (TRIM/EXTRACT/SUBSTRING).
    Falls back to the position-based regex only when the SQL can't be parsed as
    DuckDB, so the direct/comma ``FROM 'file'`` form is still caught there.

    Depends on sqlglot (pinned ``sqlglot>=30.0.0`` in pyproject) modeling a
    quoted FROM source as an ``exp.Table`` whose ``.name`` carries the path.
    That behavioral assumption has dedicated tripwire tests
    (``test_f8_sqlglot_models_file_table_source_as_table`` covers direct AND
    comma-list) so a future sqlglot upgrade that changes it fails loudly rather
    than silently regressing detection."""
    from sqlglot import exp

    if statements is _NOT_PARSED:
        statements = _duckdb_statements(sql)
    if statements is None:
        return _has_from_string_literal(sql)
    for statement in statements:
        if statement is None:
            continue
        for table in statement.find_all(exp.Table):
            if _name_looks_like_file(table.name):
                return True
    return False


def _has_embedded_catalog_statement(sql: str) -> bool:
    return SQL_EMBEDDED_CATALOG_STATEMENT_RE.search(_mask_sql_for_guard(sql.lower(), mask_comments=True)) is not None


def _has_introspection_table_source(sql: str, statements: Any = _NOT_PARSED) -> bool:
    from sqlglot import exp

    if statements is _NOT_PARSED:
        statements = _duckdb_statements(sql)
    if statements is None:
        return _has_from_string_literal(sql)
    for statement in statements:
        if statement is None:
            continue
        for table in statement.find_all(exp.Table):
            parts = (table.name, table.db, table.catalog)
            if any(part and SQL_INTROSPECTION_RE.search(part.lower()) for part in parts):
                return True
    return False


# Table functions whose target is SQL (or a table name) passed as a STRING.
# They are invisible to every name-matching gate in this module: the non-admin
# RBAC denylist below decides access by regex-matching view names in the SQL
# text, so `query('select * from ' || 'x')` names nothing it can match while
# still executing against the analytics catalog, where every view resolves.
# `query_table` and `bigquery_query` are also on `_BLOCKED_SQL_TOKENS`; that
# list cannot cover the concatenated form (nor bare `query(`, which it never
# had), so this parse-level guard is the real boundary and the tokens stay as
# defense-in-depth.
_SQL_STRING_TABLE_FUNCTIONS = frozenset(
    {
        "query",
        "query_table",
        "bigquery_query",
        "postgres_query",
        "sqlite_query",
        "mysql_query",
        # Same shape, opposite direction: the extensions that ship the `_query`
        # readers also ship these, which run an arbitrary statement string
        # against an attached database — writes included. They are not table
        # functions, so they appear in a projection rather than in FROM, and
        # none of them is on `_BLOCKED_SQL_TOKENS`. Whether they resolve
        # depends on which extensions the analytics connection has loaded;
        # naming them costs nothing and closes the case where one is.
        # (Devin Review on #1264.)
        "postgres_execute",
        "sqlite_execute",
        "mysql_execute",
    }
)

_BIGQUERY_EXTENSION_FUNCTION_PREFIX = "bigquery_"

# Fallback ONLY for unparseable SQL, mirroring `_FROM_STRING_LITERAL_RE`: the
# function name followed by its opening paren. Over-matching is acceptable on
# SQL that does not parse — it is almost certainly invalid anyway. The optional
# quote characters are there because DuckDB accepts a quoted function name
# (`"query"('…')`) and the fallback must see the same call the parser does.
_SQL_STRING_FN_RE = re.compile(
    r"""["`\[]?\b(?:"""
    + "|".join([*sorted(_SQL_STRING_TABLE_FUNCTIONS), _BIGQUERY_EXTENSION_FUNCTION_PREFIX + r"\w*"])
    + r""")\b["`\]]?\s*\("""
)


def _is_refused_table_function_name(name: str) -> bool:
    lowered = name.lower()
    return lowered in _SQL_STRING_TABLE_FUNCTIONS or lowered.startswith(_BIGQUERY_EXTENSION_FUNCTION_PREFIX)


def _anonymous_name(node) -> str:
    """The called name of an ``exp.Anonymous``, quoted or not.

    ``node.this`` is a plain ``str`` for ``query(…)`` but an ``exp.Identifier``
    for ``"query"(…)`` — a form DuckDB resolves identically. An ``isinstance
    (…, str)`` test therefore read the quoted call as "not one of ours", and
    because the statement PARSES, the text fallback never ran either: quoting
    the function name walked straight through the guard. (Devin Review on
    #1264 — filed as a question about node shape; it is a bypass.)
    """
    raw = getattr(node, "this", None)
    if isinstance(raw, str):
        return raw
    name = getattr(raw, "name", None)
    return name if isinstance(name, str) else ""


def _has_sql_string_table_function(sql: str, statements: Any = _NOT_PARSED) -> bool:
    """True if the SQL calls a table function that takes SQL/table-name as a
    string (see ``_SQL_STRING_TABLE_FUNCTIONS``).

    Detection is on the parsed tree and keys on the function NAME, which is
    what makes the evasion detectable: the argument may be computed
    (``'a' || 'b'``, ``chr(105)``) but the call itself is always an
    ``exp.Anonymous`` node carrying the literal name. Inspecting names — not
    literals — also keeps a string that merely contains the name (``WHERE note
    = 'query(1)'``) from tripping it, and leaves an identifier such as
    ``query_id`` or ``saved_queries`` alone.

    Falls back to a text scan when sqlglot cannot parse the statement, so an
    unparseable query cannot fail open. Tripwire:
    ``test_sqlglot_models_sql_string_table_function_as_anonymous``."""
    from sqlglot import exp

    if statements is _NOT_PARSED:
        statements = _duckdb_statements(sql)
    if statements is None:
        return bool(_SQL_STRING_FN_RE.search(sql.lower()))
    found_statement = False
    for statement in statements:
        if statement is None:
            continue
        found_statement = True
        for node in statement.find_all(exp.Anonymous):
            name = _anonymous_name(node)
            if name and _is_refused_table_function_name(name):
                return True
    if not found_statement:
        # sqlglot returned nothing parseable (e.g. all-None statements) —
        # treat as unparseable rather than clean.
        return bool(_SQL_STRING_FN_RE.search(sql.lower()))
    return False


_REFUSED_FUNCTIONS = frozenset(
    {
        *_SQL_STRING_TABLE_FUNCTIONS,
        "glob",
        "list_files",
        "sniff_csv",
        "write_csv",
        "write_parquet",
        "which_secret",
        "json_execute_serialized_sql",
        "checkpoint",
        "force_checkpoint",
        "enable_logging",
        "disable_logging",
        "truncate_duckdb_logs",
        "enable_profiling",
        "disable_profiling",
        "start_ui",
        "start_ui_server",
        "stop_ui_server",
        "get_ui_url",
        "ui_is_started",
        "clear_httpfs_connection_cache",
        "copy_dir",
        "set_iceberg_table_properties",
        "remove_iceberg_table_properties",
        "python_map_function",
    }
)

_REFUSED_FUNCTION_PREFIXES = (
    "read_",
    "parquet_",
    "iceberg_",
    "delta_",
    "ducklake_",
    "duckdb_",
    "pragma_",
    "postgres_",
    "sqlite_",
    "mysql_",
    "snowflake_",
    _BIGQUERY_EXTENSION_FUNCTION_PREFIX,
)

_REFUSED_FUNCTION_SUFFIXES = ("_scan", "_attach")


def _strip_trailing_semicolon_outside_comments(sql: str) -> str:
    """Blank exactly one trailing `;` from *sql* — the normalized form every
    caller downstream of ``_assert_select_only`` must agree on, so a
    statement the guard accepted embeds identically wherever it is later
    re-used (e.g. the BQ dry-run rewrite / jobs-API wrap in
    ``execute_query`` below).

    Stripped against a comments-masked copy, never the raw text: the LAST
    `;` in ``"select 1; -- generated;"`` lives INSIDE the trailing comment,
    and blindly removing that one would leave the real terminator in place —
    refusing a routine trailing-comment statement as multi-statement. Case
    is irrelevant to comment/literal detection, so this is safe to call on
    either the lower-cased guard input or the original-case ``request.sql``
    and get the same offset back.
    """
    return strip_trailing_statement_separator(sql, _mask_sql_for_guard(sql, mask_comments=True))


def _assert_select_only(sql_lower: str) -> None:
    """Raise HTTPException(400) unless ``sql_lower`` is a single SELECT/WITH
    query free of the blocked keywords/functions. ``sql_lower`` MUST already
    be ``.strip().lower()``-ed by the caller."""
    # Tolerate exactly one trailing semicolon — a routine SQL-formatting habit
    # (LLM-generated queries, most CLI/DB clients) rather than a second
    # statement. A ";" that remains after stripping it is a genuine
    # multi-statement attempt and still blocked below.
    body = _strip_trailing_semicolon_outside_comments(sql_lower)
    # The blocklist below scans for plain substrings, so it must run over a
    # copy with string/dollar-quoted literals blanked first — otherwise a
    # literal that merely CONTAINS an ordinary word like "load " or "delete "
    # (`SELECT 'load failed' AS x`), or a URL, 400s as if it were the keyword
    # (#1513). Comments stay SCANNED on purpose — see `_mask_sql_for_guard`'s
    # docstring — this blocklist is the only boundary for DML/DDL keywords,
    # so `-- drop this table` must still be caught. The single exception is the
    # `;` token, checked separately above over a comments-masked copy.
    masked_body = _mask_sql_for_guard(body, mask_comments=False)
    # `;` is checked FIRST and over a comments-MASKED copy — see
    # `_STATEMENT_SEPARATOR_TOKEN`. The extra masking pass runs only when a `;`
    # is present at all, so SQL without one keeps the exact scan it had. A
    # second statement still cannot hide behind a comment: masking a comment
    # blanks the comment, it does not blank what follows it, so
    # `select 1 -- c\n; select 2` still shows its `;`. An unterminated comment
    # or literal raises out of `_mask_sql_for_guard` as a 400 — fail closed,
    # never "assume the rest is commented out".
    if _STATEMENT_SEPARATOR_TOKEN in body and _STATEMENT_SEPARATOR_TOKEN in _mask_sql_for_guard(
        body, mask_comments=True
    ):
        raise HTTPException(status_code=400, detail=_MULTI_STATEMENT_MESSAGE)
    keyword_body = _scan_and_mask_sql(body, mask_comments=False, strict=True, mask_identifiers=True)
    _blocked_message = _blocked_token_message(masked_body, keyword_body, scan_statement_separator=False)
    if _blocked_message is not None:
        raise HTTPException(status_code=400, detail=_blocked_message)
    # File-path table source anywhere in the FROM graph (direct / comma-list /
    # glob), detected precisely via sqlglot — the position regex is used only as
    # the parse-failure fallback inside _has_file_table_source, so functional
    # FROM clauses (TRIM/EXTRACT/SUBSTRING) don't false-positive.
    statements = _duckdb_statements(body)
    if _has_file_table_source(body, statements):
        raise HTTPException(
            status_code=400,
            detail="File-path table sources are not allowed; query registered views by name",
        )
    if _has_introspection_table_source(body, statements) or _has_embedded_catalog_statement(body):
        raise HTTPException(status_code=400, detail=_CATALOG_METADATA_MESSAGE)
    # Agnes's own access-policy functions (`agnes_hmac`) are registered on the
    # very connection this statement runs on, so a caller could otherwise call
    # them directly — and `agnes_hmac('alice@example.com')` next to a column
    # masked with `pseudonymize_keyed` is exactly the dictionary attack the
    # instance key was bought to prevent. Reserved for policy bodies, which are
    # spliced in AFTER this guard (see `rewrite_sql` below) and are therefore
    # unaffected. Substring scan over the guard-masked body — a literal that
    # merely mentions the name must not 400 — same shape as the blocklist above.
    for _reserved in sorted(POLICY_UDF_NAMES):
        if _reserved in masked_body:
            raise HTTPException(
                status_code=400,
                detail=(f"{_reserved}() is reserved for access-policy bodies and cannot be called from a query"),
            )
    # SQL-as-a-string table functions (query/query_table/…): their target never
    # appears as a matchable token, so the RBAC name denylist cannot see it.
    if _has_sql_string_table_function(body, statements):
        raise HTTPException(
            status_code=400,
            detail=(
                "Table functions that take SQL or a table path as a string (query, query_table, "
                "bigquery_query and the other BigQuery extension functions, …) are not allowed; "
                "query registered views by name"
            ),
        )
    # Accept any whitespace (newline, tab, space) after the keyword so
    # multi-line SQL doesn't 400 on `SELECT\n  col, ...`. Strip leading `--`
    # / `/* */` comments first so a query whose stored SQL opens with a header
    # comment isn't rejected — DuckDB and the local `agnes query` path tolerate
    # them. The blocklist above still scans the full SQL, so a comment can't
    # smuggle a blocked keyword through.
    if not re.match(r"^(select|with)\s", _strip_leading_sql_comments(body)):
        raise HTTPException(status_code=400, detail="Query must start with SELECT or WITH")


def _assert_no_empty_policy_mapping(policied_table_ids) -> None:
    """S3 (RLS review, #1979; shared across surfaces since #2147): refuse a
    live read through a policy whose ``policy_mapping`` dependency is empty
    or never synced, rather than let it silently return `row_count: 0` for
    everyone -- indistinguishable from "you legitimately have no data"
    (docs/table-access-policies.md's "empty-mapping trap" / §15.1).

    ``policied_table_ids`` is `rewrite_sql`'s own output: it already
    excludes the admin-bypass case (`relation.policied is False` never
    lands in that list, see `rewrite_sql`'s own filtering), so this
    function does not need to re-check the admin bypass itself -- an
    unrestricted admin never joins the mapping table in the first place,
    exactly mirroring `_table_policy_diagnosis`'s own
    `if relation.policied:` gate on this same check (§15.1's admin-bypass
    note).

    A thin per-table loop over
    ``app.api.access_policy_http.assert_no_empty_policy_mapping`` -- the ONE
    HTTP-shaping implementation every read surface that actually executes a
    policied relation calls (`GET /api/v2/sample`, `POST /api/v2/scan`,
    `POST /api/mcp/query-table/{id}` besides this one), so the reason code,
    field names and datetime serialization can never drift between them.
    """
    if not policied_table_ids:
        return
    repo = table_registry_repo()
    for table_id in policied_table_ids:
        assert_no_empty_policy_mapping(table_id=table_id, row=repo.get(table_id))


@dataclasses.dataclass(slots=True)
class QueryResult:
    """One executed catalog statement, engine-agnostic.

    What :func:`run_catalog_query` returns and the route turns back into a
    :class:`QueryResponse`. It carries the two disclosure fields
    (``row_scope``, ``semantic_validation``) too, so the route stays a pure
    projection and nothing about the answer is decided twice.
    """

    columns: list
    rows: list
    truncated: bool
    bytes_scanned: int | None
    duration_ms: int
    bytes_scanned_basis: str | None = None
    row_scope: dict | None = None
    semantic_validation: dict | None = None
    dry_run_report: "QueryDryRunResponse | None" = None
    truncated_reason: QueryTruncatedReason | None = None
    truncated_limit: int | None = None

    @classmethod
    def planned(cls, report: "QueryDryRunResponse", t0: float) -> "QueryResult":
        return cls(
            columns=[],
            rows=[],
            truncated=False,
            bytes_scanned=report.estimated_bytes,
            duration_ms=int((time.monotonic() - t0) * 1000),
            row_scope=report.row_scope,
            dry_run_report=report,
        )

    @classmethod
    def of(cls, response: "QueryResponse", t0: float) -> "QueryResult":
        return cls(
            columns=list(response.columns),
            rows=list(response.rows),
            truncated=bool(response.truncated),
            truncated_reason=response.truncated_reason,
            truncated_limit=response.truncated_limit,
            bytes_scanned=response.bytes_scanned,
            bytes_scanned_basis=response.bytes_scanned_basis,
            duration_ms=int((time.monotonic() - t0) * 1000),
            row_scope=response.row_scope,
            semantic_validation=response.semantic_validation,
        )


def _arm_query_deadline(analytics, timeout_s: float | None):
    """Interrupt ``analytics`` after ``timeout_s`` seconds, or return ``None``.

    Thin alias of :func:`src.query_deadline.arm_query_deadline`, which the
    internal-tables executor shares — so the deadline binds BOTH engines a
    statement can run on, not only the analytics connection.
    """
    return arm_query_deadline(analytics, timeout_s)


class _StepTimings:
    def __init__(self, started: float) -> None:
        self._last = started
        self._cpu_started = time.thread_time()
        self._seconds: dict[str, float] = {}

    def lap(self, step: str) -> None:
        now = time.monotonic()
        self._seconds[step] = self._seconds.get(step, 0.0) + max(0.0, now - self._last)
        self._last = now

    def skip(self) -> None:
        self._last = time.monotonic()

    def audit_params(self) -> dict[str, int]:
        params = {step: int(seconds * 1000) for step, seconds in self._seconds.items()}
        params["thread_cpu_ms"] = max(0, int((time.thread_time() - self._cpu_started) * 1000))
        return params


def _remaining_deadline(timeout_s: float | None, started: float) -> float | None:
    if not timeout_s or timeout_s <= 0:
        return None
    remaining = float(timeout_s) - (time.monotonic() - started)
    if remaining <= 0:
        raise HTTPException(status_code=400, detail="Query error: query timed out")
    return remaining


def _audit_query_http_error(
    user, sql: str, exc: HTTPException, t0: float, *, action: str | None, dry_run: bool, delegated: bool = False
):
    params: dict[str, object] = {"duration_ms": int((time.monotonic() - t0) * 1000)}
    internal_refs = find_internal_refs(_mask_sql_noise(sql))
    if internal_refs:
        action = "query.internal"
        resource = "table:" + ",".join(internal_refs)
        audit_sql = sql
        if ";" in sql:
            with contextlib.suppress(HTTPException):
                audit_sql = _strip_trailing_semicolon_outside_comments(sql)
        params.update(
            sql_hash=_internal_query_sql_hash(audit_sql, dry_run=dry_run),
            internal_tables=internal_refs,
            refusal="prelude",
            **_principal_audit_fields(user),
        )
        if dry_run:
            params["engine"] = "duckdb"
    elif action is None:
        return
    else:
        first_table = _first_table_from_sql(sql)
        resource = f"table:{first_table}" if first_table else "adhoc"
        params["sql_hash"] = hash_args(sql)
    if delegated:
        params["credential"] = "delegated"
    log_safe(
        user_id=_identity_for_audit(user)[0],
        action=_audit_action(dry_run, action),
        resource=resource[:256],
        params=with_data_app_slug(params, user),
        result=f"error.{exc.status_code}",
        client_kind=client_kind_from_user(user),
    )


def _refuse_internal_tables_with_source_paths(sql: str) -> None:
    if not find_internal_refs(sql):
        return
    masked = _mask_backticks(sql)
    if BQ_PATH.search(masked) or SF_PATH.search(masked) or KBC_PATH.search(masked) or _BACKTICK_FULL_PATH.search(sql):
        raise HTTPException(
            status_code=400,
            detail="Internal tables can't be combined with `bq.*`, `sf.*` or `kbc.*` paths in a single SELECT (v1 limitation).",
        )


def _refuse_unregistered_bq_path_text(sql: str) -> None:
    try:
        scanned = _mask_comments_for_path_scan(sql)
    except HTTPException:
        return
    repo = table_registry_repo()
    for m in BQ_PATH.finditer(scanned):
        _row, detail = _bq_path_resolution(
            m.group(1).strip('"'),
            m.group(2).strip('"'),
            rows=(),
            repo=repo,
            is_admin=True,
            accessible_set=None,
            data_project="",
        )
        if detail is not None:
            raise HTTPException(status_code=403, detail=detail)


_DRY_RUN_AUDIT_ACTION = "query.dry_run"

_DRY_RUN_NOTE_LOCAL = "The statement runs on the server's DuckDB, which gives no byte estimate."
_DRY_RUN_NOTE_DATABRICKS = "Databricks has no dry run, so there is no byte estimate."
_DRY_RUN_NOTE_PASSTHROUGH = (
    "The statement runs under your own BigQuery identity, which cannot dry-run; "
    "BigQuery enforces the scan cap when the statement runs."
)
_DRY_RUN_WITHHELD_ACCESS_POLICY = "access_policy"


def _audit_action(dry_run: bool, action: str) -> str:
    return _DRY_RUN_AUDIT_ACTION if dry_run else action


def _audit_dry_run(user, sql: str, report: "QueryDryRunResponse", t0: float, *, delegated: bool = False) -> None:
    first_table = _first_table_from_sql(sql)
    params = {
        "sql_hash": hash_args(sql or ""),
        "engine": report.engine,
        "estimated_bytes": report.estimated_bytes,
        "would_exceed_scan_cap": report.would_exceed_scan_cap,
        "rewritten_sql_withheld": report.rewritten_sql_withheld,
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }
    if delegated:
        params["credential"] = "delegated"
    log_safe(
        user_id=_identity_for_audit(user)[0],
        action=_DRY_RUN_AUDIT_ACTION,
        resource=(f"table:{first_table}" if first_table else "adhoc")[:256],
        params=params,
        result="success",
        client_kind=client_kind_from_user(user),
    )


def _without_literals_and_comments(sql_lower: str, engine: str) -> str:
    from src.sql_masking import UnterminatedSqlLiteralError, mask_engine_sql

    if engine == "duckdb":
        return _mask_sql_noise(sql_lower)
    try:
        return mask_engine_sql(sql_lower, dialect=engine, mask_identifiers=False)
    except UnterminatedSqlLiteralError:
        return sql_lower


def _policy_tables_touched(sql: str, sql_lower: str, policied_table_ids, bq_referenced: list, engine: str) -> list[str]:
    touched = set(policied_table_ids or ())
    touched.update(r["id"] for r in bq_referenced if r.get("id") and r.get("access_policy_sql"))
    for rows in referenced_remote_rows(sql, sql_lower).values():
        touched.update(r["id"] for r in rows if r.get("id") and r.get("access_policy_sql"))
    masked = mask_backticks(_without_literals_and_comments(sql_lower, engine))
    for row in table_registry_repo().list_all():
        name = row.get("name")
        if not (row.get("id") and row.get("access_policy_sql") and name):
            continue
        if name_reference_re(str(name).lower()).search(masked):
            touched.add(row["id"])
    return sorted(touched)


@contextlib.contextmanager
def _policy_errors_as_http(sql: str, conn, user, allowed):
    try:
        yield
    except PolicyNameCollision as exc:
        raise HTTPException(
            status_code=400,
            detail={"reason": "policy_name_collision", "table": exc.table_id, "fix": "rename your CTE"},
        ) from exc
    except PolicyIdentityUnresolvable as identity_exc:
        raise HTTPException(status_code=403, detail=identity_exc.detail()) from identity_exc
    except PolicyError as exc:
        _raise_user_sql_policy_error(exc, sql, conn, user, allowed)


def _attach_remote_catalogs_if_referenced(analytics, sql: str, sql_lower: str, dry_run_set: list) -> None:
    if (
        dry_run_set
        or _REMOTE_ALIAS_RE.search(sql_lower)
        or referenced_remote_rows(sql, sql_lower)
        or _names_attach_only_remote_row(sql_lower)
    ):
        attach_remote_catalogs(analytics)


def _bind_without_running(analytics, sql: str, params) -> None:
    statements = analytics.extract_statements(sql)
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        return
    explain(analytics, sql, params)


def _dry_run_report(
    *,
    request: "QueryRequest",
    sql_lower: str,
    user,
    conn,
    allowed,
    analytics,
    local_gate,
    routing: "_BqRouting",
    dbx_plan: dict | None,
    passthrough: "_Passthrough | None",
    dry_run_set: list,
    name_lookups: list,
    bq_referenced: list,
    policied_table_ids: list,
    policy_rewritten_sql: str,
    policy_params,
    scanned_bytes: int | None,
    service_bq,
) -> "QueryDryRunResponse":
    cap_bytes = _default_remote_query_cap_bytes()
    report = QueryDryRunResponse(
        engine="duckdb",
        row_scope=row_scope_payload(policied_table_ids, policy_restricted_tables(policied_table_ids, user, conn)),
    )
    if dbx_plan is not None:
        report.engine = "databricks"
        report.estimated_bytes_note = _DRY_RUN_NOTE_DATABRICKS
        shown_sql = dbx_plan["sql"]
    elif passthrough is not None:
        report.engine = "bigquery"
        report.estimated_bytes_note = _DRY_RUN_NOTE_PASSTHROUGH
        report.scan_cap_bytes = passthrough.max_bytes_billed
        if policied_table_ids:
            with _policy_errors_as_http(request.sql, conn, user, allowed):
                _execute_policied_remote_bq(
                    request.sql,
                    user,
                    passthrough.bq,
                    name_lookups=name_lookups,
                    labels=job_labels_for(user, "query"),
                    expected_ids=policied_table_ids,
                    dry_run=True,
                )
        shown_sql = passthrough.inner_sql
    else:
        _rewritten, did_rewrite, _billing, inner_sql = routing.execution_plan()
        if did_rewrite:
            report.engine = "bigquery"
            if policied_table_ids:
                with _policy_errors_as_http(request.sql, conn, user, allowed):
                    _execute_policied_remote_bq(
                        request.sql,
                        user,
                        service_bq(),
                        name_lookups=name_lookups,
                        labels=job_labels_for(user, "query"),
                        expected_ids=policied_table_ids,
                        dry_run=True,
                    )
            else:
                _assert_service_bigquery_statement(user, inner_sql)
            shown_sql = inner_sql
        else:
            local_gate.enforce()
            _assert_service_bigquery_rows(user, _bigquery_rows_in(bq_referenced))
            if policied_table_ids:
                assert_policied_reads_unique(analytics, policied_table_ids, user)
            _attach_remote_catalogs_if_referenced(analytics, request.sql, sql_lower, dry_run_set)
            _bind_without_running(analytics, policy_rewritten_sql, policy_params)
            shown_sql = request.sql
        if dry_run_set:
            report.estimated_bytes = scanned_bytes
            report.scan_cap_bytes = cap_bytes if cap_bytes > 0 else None
            report.would_exceed_scan_cap = bool(cap_bytes > 0 and (scanned_bytes or 0) > cap_bytes)
            if report.would_exceed_scan_cap:
                report.scan_cap_suggestion = _scan_cap_suggestion(_view_targets_in(dry_run_set))
        else:
            report.estimated_bytes_note = _DRY_RUN_NOTE_LOCAL
    if _policy_tables_touched(request.sql, sql_lower, policied_table_ids, bq_referenced, report.engine):
        report.rewritten_sql_withheld = _DRY_RUN_WITHHELD_ACCESS_POLICY
    else:
        report.rewritten_sql = shown_sql
    return report


def _joinable_registered_rows(references, user, conn, sql_lower: str) -> list[dict]:
    from src.repositories import use_pg

    rows = [
        row
        for row in table_registry_repo().list_all()
        if row.get("id")
        and not is_internal_table(row["id"])
        and (references(str(row["id"]).lower()) or references(view_name_for_registry_row(row).lower()))
    ]
    for row in rows:
        rid = str(row["id"])
        require_table_access(user, rid, conn, surface="query")
        reason = (
            "joins happen only on a Postgres-backed instance"
            if not use_pg()
            else "it has an access policy, and only registered tables without one join built-in tables"
            if row.get("access_policy_sql")
            else "its rows are not stored on the server"
            if not _schema_is_read_locally(row)
            else None
        )
        if reason:
            raise HTTPException(
                status_code=400,
                detail=f"Built-in tables can't be joined with registered table {rid!r} in a single SELECT: {reason}.",
            )
    if rows:
        _refuse_materialized_bigquery_reference(sql_lower, user, references)
    return rows


def _prepare_catalog_request(
    sql: str, *, max_rows: int, user, conn, local_gate, analytics=None
) -> tuple[QueryRequest, str, list[str], list[dict]]:
    request = QueryRequest(sql=sql, limit=max_rows)
    sql_lower = request.sql.strip().lower()

    _extra_deny("select_only", sql_lower, lambda: _assert_select_only(sql_lower))

    # One trailing `;` is now accepted (it is a terminator, not a second
    # statement), so normalize it away HERE, once, instead of at each place
    # that embeds the statement. Two reasons this is the boundary and not a
    # sixth site-local strip:
    #
    #   - `_bq_quota_and_cap_guard` below passes `request.sql` through
    #     `_rewrite_user_sql_for_bq_dry_run` — a purely textual rewrite that
    #     preserves the terminator — into a BigQuery dry run. If BQ classifies
    #     a `;`-terminated text as a script, the dry run reports
    #     `totalBytesProcessed: 0` and the scan cap silently passes a query it
    #     was meant to measure. That is a cost guardrail reading zero, not an
    #     error message, and it is not something this repo's tests can
    #     observe. Normalizing removes the question rather than answering it.
    #   - The jobs-API execution wrap at the bottom of the BQ arm nests the
    #     statement inside a dollar-quoted payload, so DuckDB never sees the
    #     `;` — but BigQuery does, verbatim.
    #
    # Accepted/rejected outcomes do not change: the guard above has already
    # ruled on the statement, and `sql_lower` is recomputed from the
    # normalized text so every check below reads the same string that runs.
    request.sql = _strip_trailing_semicolon_outside_comments(request.sql)
    sql_lower = request.sql.strip().lower()

    internal_refs = find_internal_refs(request.sql)
    if internal_refs:
        parsed = local_gate.enforce()
        if isinstance(user, PRINCIPAL_TYPES):
            for _rid in internal_refs:
                if withheld_from_sessions(_rid):
                    raise HTTPException(
                        status_code=403,
                        detail=f"Table '{_rid}' is not available to chat and agent sessions.",
                    )
        # Principals are skipped deliberately (spec §2 carve-out — see
        # `src.rbac.can_access_table`): they have no stack, and
        # `_run_internal_query` binds them to an identity shim that matches
        # no user's rows.
        if not isinstance(user, PRINCIPAL_TYPES):
            for _rid in internal_refs:
                require_table_access(user, _rid, conn, surface="query.internal")
        registered = _joinable_registered_rows(_relation_names_test(parsed), user, conn, sql_lower)
        if registered and analytics is None:
            from src.sql_gate import catalog_unavailable_refusal, refusal_to_http

            raise refusal_to_http(catalog_unavailable_refusal())
        return request, sql_lower, internal_refs, registered
    return request, sql_lower, internal_refs, []


def _catalog_request_prelude(
    sql: str, *, max_rows: int, user, conn, timeout_s, local_gate, _t0: float, dry_run: bool = False, analytics=None
):
    try:
        request, sql_lower, internal_refs, registered = _prepare_catalog_request(
            sql, max_rows=max_rows, user=user, conn=conn, local_gate=local_gate, analytics=analytics
        )
    except HTTPException as exc:
        _audit_query_http_error(user, sql, exc, _t0, action=None, dry_run=dry_run)
        raise

    if internal_refs:
        if dry_run:
            *_planned, row_scope = _execute_internal_statement(
                request,
                user,
                conn,
                _t0,
                internal_refs,
                timeout_s=timeout_s,
                plan_only=True,
                registered=registered,
                registered_source=analytics,
            )
            report = QueryDryRunResponse(
                engine="duckdb",
                estimated_bytes_note=_DRY_RUN_NOTE_LOCAL,
                rewritten_sql=request.sql,
                row_scope=row_scope,
            )
            _audit_dry_run(user, request.sql, report, _t0)
            return request, sql_lower, QueryResult.planned(report, _t0)
        return (
            request,
            sql_lower,
            QueryResult.of(
                _run_internal_query(
                    request,
                    user,
                    conn,
                    _t0,
                    internal_refs,
                    timeout_s=timeout_s,
                    registered=registered,
                    registered_source=analytics,
                ),
                _t0,
            ),
        )
    return request, sql_lower, None


def _run_internal_query_without_analytics(
    sql: str, *, max_rows: int, user, conn, timeout_s, allowed, _t0: float, dry_run: bool = False
):
    from src.sql_gate import catalog_unavailable_refusal, refusal_to_http

    try:
        _refuse_internal_tables_with_source_paths(sql)
        local_gate = _internal_only_sql_gate(sql, user=user, sys_conn=conn, allowed=allowed)
    except HTTPException as exc:
        _audit_query_http_error(user, sql, exc, _t0, action="query.local", dry_run=dry_run)
        raise
    _request, _sql_lower, internal_result = _catalog_request_prelude(
        sql,
        max_rows=max_rows,
        user=user,
        conn=conn,
        timeout_s=timeout_s,
        local_gate=local_gate,
        _t0=_t0,
        dry_run=dry_run,
    )
    if internal_result is None:
        raise refusal_to_http(catalog_unavailable_refusal())
    return internal_result


def _within_request_read_scopes(fn):
    @functools.wraps(fn)
    def scoped(*args, **kwargs):
        with table_registry_read_scope(), inspection_scope():
            return fn(*args, **kwargs)

    return scoped


def _schema_is_read_locally(row: dict) -> bool:
    query_mode = row.get("query_mode") or ""
    if query_mode == "remote":
        return False
    return row.get("source_type") != "bigquery" or query_mode == "materialized"


def _visible_columns_for(user: dict, conn: duckdb.DuckDBPyConnection | None) -> Callable[[str], list[str] | None]:
    def columns_of(name: str) -> list[str] | None:
        from app.api.v2_schema import build_schema

        wanted = name.lower()
        row = next(
            (
                row
                for row in table_registry_repo().list_all()
                if view_name_for_registry_row(row).lower() == wanted or str(row.get("id", "")).lower() == wanted
            ),
            None,
        )
        if row is None or not _schema_is_read_locally(row):
            return None
        payload = build_schema(cast(duckdb.DuckDBPyConnection, conn), user, row["id"], bq=get_bq_access())
        return [str(column["name"]) for column in payload.get("columns") or [] if column.get("name")]

    return columns_of


@_within_request_read_scopes
def run_catalog_query(
    sql: str,
    *,
    user: dict,
    max_rows: int = 1000,
    timeout_s: float | None = None,
    http_request: Request | None = None,
    conn: duckdb.DuckDBPyConnection | None = None,
    shared_identity: bool = False,
    dry_run: bool = False,
    inputs: Mapping[str, query_inputs.InputRelation] | None = None,
    semantic_advisory: bool = True,
) -> QueryResult:
    """Run ONE catalog statement under ``user``'s authority.

    This is the whole of what ``POST /api/query`` does, minus the HTTP shell:
    the SELECT-only guard, the internal-tables short-circuit, catalog RBAC,
    access-policy substitution, the BigQuery and Databricks guardrails and
    caps, execution, the semantic advisory and the audit write. The route
    below is a projection of the result; ``src.artifacts.query_runner.
    CatalogRunner`` is the second caller, which is the point — artifact live
    data must not be able to reach data an analyst typing the same SQL could
    not, and the only way to guarantee that is for both to run this code.

    ``conn`` is the system-state connection the route gets from ``_get_db``:
    ``None`` on a Postgres instance (state lives in PG and every consumer
    goes through the repository factory) and a system-DuckDB handle
    otherwise. A non-HTTP caller on Postgres — where artifacts live, PG-only
    under the A3 ratchet — passes nothing and gets the same ``None`` the
    dependency would have yielded.
    """
    _assert_sql_within_length_cap(sql)
    _t0 = time.monotonic()
    sql, _rewritten_paths = _rewrite_registered_bq_paths(user, sql, conn)
    if isinstance(user, ChannelPrincipal) and find_internal_refs(sql):
        refusal = HTTPException(status_code=403, detail="channel_internal_tables_not_available")
        _audit_query_http_error(user, sql, refusal, _t0, action=None, dry_run=dry_run)
        raise refusal
    if inputs and find_internal_refs(sql):
        raise _inputs_not_local()
    _steps = _StepTimings(_t0)
    allowed = _allowed_tables_for_gates(user, conn)
    input_names = query_inputs.names(inputs)
    loaded: list[str] = []
    _steps.lap("access_ms")
    try:
        analytics = get_analytics_db_readonly(attach_remote=False)
        _steps.lap("connect_ms")
    except Exception:
        if not find_internal_refs(sql):
            raise
        return _run_internal_query_without_analytics(
            sql,
            max_rows=max_rows,
            user=user,
            conn=conn,
            timeout_s=timeout_s,
            allowed=allowed,
            _t0=_t0,
            dry_run=dry_run,
        )
    try:
        try:
            bq_routing = _plan_bq_routing(sql, conn)
        except HTTPException as exc:
            _audit_query_http_error(user, sql, exc, _t0, action=None, dry_run=dry_run)
            raise
        try:
            _refuse_internal_tables_with_source_paths(sql)
            if not bq_routing.databricks:
                _refuse_unregistered_bq_path_text(sql)
            if inputs and (bq_routing.databricks or bq_routing.pushes_down):
                raise _inputs_not_local()
            if inputs:
                _steps.lap("gate_ms")
                loaded = query_inputs.register(analytics, inputs)
                _steps.lap("inputs_ms")
            local_gate = _run_sql_gate(
                sql,
                analytics=analytics,
                user=user,
                sys_conn=conn,
                allowed=allowed,
                routing=bq_routing,
                input_names=input_names,
            )
        except HTTPException as exc:
            _audit_query_http_error(user, sql, exc, _t0, action="query.local", dry_run=dry_run)
            raise
        request, sql_lower, internal_result = _catalog_request_prelude(
            sql,
            max_rows=max_rows,
            user=user,
            conn=conn,
            timeout_s=timeout_s,
            local_gate=local_gate,
            _t0=_t0,
            dry_run=dry_run,
            analytics=analytics,
        )
        _steps.lap("gate_ms")
    except BaseException:
        _release_analytics(analytics, loaded)
        raise
    if internal_result is not None:
        _release_analytics(analytics, loaded)
        return internal_result

    _deadline = _arm_query_deadline(analytics, timeout_s)
    _steps.skip()
    # Track whether this query touched BQ-remote tables (set below in _bq_guardrail_inputs).
    # Used for audit action selection (query.remote vs query.local) and bytes_scanned.
    _dry_run_set: list = []
    _bq_referenced: list = []
    # Databricks counterparts of `_dry_run_set`: the plan (None unless this
    # statement runs on a warehouse) and the result bytes it reported. Bound
    # here so the response/audit tail below sees them on every path, including
    # the ones that raise before planning.
    _dbx_plan: dict | None = None
    _dbx_bytes: int | None = None
    # Which engine actually COMPOSED and ran the statement — the dialect the
    # numbers below were produced in, not "a BQ table was mentioned". Only
    # the branch that executes may set it, because the two BQ paths that
    # look remote from the outside are not: a cross-source JOIN makes the
    # rewriter bail and DuckDB run the SQL, and a BQ parse error falls back
    # to DuckDB after the rewrite. Judging a semantic metric's declared
    # dialect against `_dry_run_set` instead would warn against DuckDB-only
    # metrics on those paths and stay silent on BigQuery-only ones.
    _executed_engine = "duckdb"
    _passthrough: _Passthrough | None = None
    _bq_job_info: dict = {}
    try:
        # Non-admin SQL RBAC: catalog gate (#868) + master-view-name denylist +
        # internal-extract-table denylist (M1). Shared with the snapshot path
        # via _enforce_non_admin_sql_rbac; no-op for admins (allowed is None).
        references = local_gate.reference_test(sql_lower)
        _enforce_non_admin_sql_rbac(analytics, sql_lower, allowed, references, user, input_names=input_names)
        _refuse_materialized_bigquery_reference(sql_lower, user, references)

        # Table access policies (§5/§6): substitute every policied table
        # reference in the caller's SQL with its resolved, caller-scoped
        # relation. No special-casing for admins here — policied_relation
        # already returns the passthrough (unfiltered) relation for a
        # full-surface admin, so this call is a no-op for them too. Inert
        # (byte-identical SQL, empty params) unless a table this query
        # touches actually carries a policy.
        try:
            policy_rewritten_sql, policy_params, policied_table_ids = rewrite_sql(
                request.sql,
                user,
                dialect=_policy_parse_dialect(request.sql, sql_lower),
                fallback_dialect="bigquery" if bq_routing.pushes_down else None,
            )
        except PolicyNameCollision as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "reason": "policy_name_collision",
                    "table": exc.table_id,
                    "fix": "rename your CTE",
                },
            ) from exc
        except PolicyIdentityUnresolvable as identity_exc:
            raise HTTPException(status_code=403, detail=identity_exc.detail()) from identity_exc
        except PolicyError as exc:
            # Never fall back to the unfiltered table (§17). The raw
            # engine/parse detail is deliberately not surfaced (§16) — a
            # failing policy's error can quote literal values from the
            # policy body.
            _raise_user_sql_policy_error(exc, request.sql, conn, user, allowed)

        # S3 (RLS review, #1979): an empty/never-synced `policy_mapping`
        # dependency (§15.1) must fail closed with a NAMED reason, not a
        # silent, indistinguishable-from-legitimate empty result. Placed
        # right after `policied_table_ids` is known and before ANY engine
        # (local DuckDB, Databricks, BigQuery push-down/policied-direct)
        # executes anything, so the check covers every branch below rather
        # than needing to be duplicated per engine.
        _assert_no_empty_policy_mapping(policied_table_ids)

        # ---- Which remote engine, if any, runs this statement -------------
        # `None` for an all-local query and for BigQuery, which keeps its own
        # (unchanged) guardrail below; a plan dict when the statement resolves
        # to a Databricks warehouse. Referencing both engines at once is
        # refused inside the planner — there is no join layer between them.
        _dbx_plan = _databricks_remote_plan(request.sql, sql_lower, conn, user, allowed)
        if inputs and _dbx_plan is not None:
            raise _inputs_not_local()
        if (_dbx_plan is None) == bq_routing.databricks:
            local_gate.enforce()
        if _dbx_plan is not None and policied_table_ids:
            # The statement runs on the warehouse, so the policy has to travel
            # with it: substituted into the SQL and its identity values bound
            # as request parameters. Any failure below denies (§17) — there is
            # no branch that forwards the unfiltered statement.
            try:
                _apply_databricks_policies(_dbx_plan, request.sql, user, expected_ids=policied_table_ids)
            except PolicyNameCollision as exc:
                raise HTTPException(
                    status_code=400,
                    detail={"reason": "policy_name_collision", "table": exc.table_id, "fix": "rename your CTE"},
                ) from exc
            except PolicyIdentityUnresolvable as identity_exc:
                raise HTTPException(status_code=403, detail=identity_exc.detail()) from identity_exc
            except PolicyError as exc:
                _raise_user_sql_policy_error(exc, request.sql, conn, user, allowed)

        # ---- #160 BQ remote-row guardrail + RBAC patch -------------------
        dry_run_set, name_lookups, blocked_bq_path = (
            ([], [], None)
            if _dbx_plan is not None
            else _bq_guardrail_inputs(
                request.sql,
                sql_lower,
                conn,
                user,
                allowed,
                referenced=_bq_referenced,
            )
        )
        _dry_run_set = dry_run_set  # expose to outer scope for audit
        if blocked_bq_path is not None:
            _refuse_blocked_bq_path(user, request.sql, conn, blocked_bq_path)

        # Snowflake direct-path guard. The SF extension runs inside DuckDB,
        # but ``sf."schema"."table"`` bypasses master views, so it needs the
        # same registration + RBAC check as ``bq.*``.
        blocked_sf_path = _sf_guardrail_inputs(
            request.sql,
            sql_lower,
            conn,
            user,
            allowed,
        )
        if blocked_sf_path is not None:
            _extra_deny("sf_paths", sql_lower, functools.partial(_raise_forbidden, blocked_sf_path))

        # Keboola direct-path guard (#1492) — same shape as sf: the extension
        # resolves locally, but `kbc."bucket"."table"` rides the instance
        # storage token and bypasses master-view RBAC.
        blocked_kbc_path = _kbc_guardrail_inputs(
            request.sql,
            sql_lower,
            conn,
            user,
            allowed,
        )
        if blocked_kbc_path is not None:
            _extra_deny("kbc_paths", sql_lower, functools.partial(_raise_forbidden, blocked_kbc_path))

        _refuse_large_keboola_remote_scan(request.sql, allowed, analytics)

        # Issue #160 §4.3.3 — concurrent-slot guard MUST wrap the actual
        # `analytics.execute(request.sql)` call (which is what triggers the
        # BQ scan when DuckDB resolves the master view), not just the
        # dry-run. Devin Review on PR #168 caught this — earlier
        # implementation released the slot before execute. Use a context
        # manager so dry-run + cap check + execute + record_bytes all run
        # inside the slot.
        # Match /api/v2/scan's user_id key shape (`email or "anon"`) so the
        # shared QuotaTracker singleton sees the SAME key for both endpoints.
        # Earlier `id or email` ordering keyed BQ bytes on UUID for /api/query
        # vs email for /api/v2/scan — the per-user daily cap was effectively
        # doubled because the two paths tracked under different keys.
        # Devin Review #2 caught this on PR #168.
        # A restricted principal (co-session / agent-session) has no
        # ".get" — resolve via _identity_for_audit (owner identity for an
        # AgentPrincipal, "anon" for a SessionPrincipal's shared bucket;
        # this is bookkeeping, not an authorization decision).
        user_id = _quota_key(user)
        if dry_run_set:
            _passthrough = _passthrough_bq_or_none(
                user,
                http_request,
                rows=_bigquery_rows_in(_bq_referenced),
                routing=bq_routing,
                quota_user_id=user_id,
                shared_identity=shared_identity,
            )
            if _passthrough is None:
                _assert_service_catalog_names(user, request.sql, conn)
            elif inputs:
                raise _inputs_not_local()
        guard = (
            _bq_quota_and_cap_guard(
                user_id=user_id,
                user=user,
                dry_run_set=dry_run_set,
                name_lookups=name_lookups,
                sql=request.sql,
                user_bq=_passthrough.bq if _passthrough is not None else None,
                enforce_cap=not dry_run,
            )
            if dry_run_set
            else contextlib.nullcontext()
        )
        _steps.lap("access_ms")
        with bq_references.statement_scope(), guard as _guard_bytes:
            if dry_run:
                report = _dry_run_report(
                    request=request,
                    sql_lower=sql_lower,
                    user=user,
                    conn=conn,
                    allowed=allowed,
                    analytics=analytics,
                    local_gate=local_gate,
                    routing=bq_routing,
                    dbx_plan=_dbx_plan,
                    passthrough=_passthrough,
                    dry_run_set=dry_run_set,
                    name_lookups=name_lookups,
                    bq_referenced=_bq_referenced,
                    policied_table_ids=policied_table_ids,
                    policy_rewritten_sql=policy_rewritten_sql,
                    policy_params=policy_params,
                    scanned_bytes=_guard_bytes,
                    service_bq=get_bq_access,
                )
                _audit_dry_run(user, request.sql, report, _t0, delegated=_passthrough is not None)
                return QueryResult.planned(report, _t0)
            row_ceiling = _max_query_rows()
            row_limit = min(request.limit, row_ceiling)
            result_bytes_cap = max_result_bytes()
            if _dbx_plan is not None:
                # Databricks: the statement was rewritten to warehouse-native
                # SQL by the planner and runs there whole — there is no local
                # fallback path to fall through to, because the parquet a
                # `query_mode='remote'` row would need does not exist on this
                # server. Bytes are reported for disclosure only; unlike
                # BigQuery they are result bytes, not scanned bytes, so they
                # are deliberately NOT billed against the BQ daily byte quota
                # (which prices a different thing on a different engine).
                columns, rows, remote_row_cut, _dbx_bytes = _execute_databricks_plan(
                    _dbx_plan, row_limit, user_id, timeout_s=_remaining_deadline(timeout_s, _t0)
                )
                rows, cutoff = iter_rows(rows, row_limit, result_bytes_cap)
                if cutoff is None and remote_row_cut:
                    cutoff = "rows"
                _executed_engine = "databricks"
            elif _passthrough is not None:
                try:
                    table, _bq_job_info = _run_passthrough_select(
                        _passthrough,
                        request.sql,
                        user,
                        name_lookups=name_lookups,
                        policied_table_ids=policied_table_ids,
                        dry_run_set=dry_run_set,
                        outer_limit=row_limit + 1,
                        timeout_s=_remaining_deadline(timeout_s, _t0),
                    )
                except PolicyNameCollision as exc:
                    raise HTTPException(
                        status_code=400,
                        detail={"reason": "policy_name_collision", "table": exc.table_id, "fix": "rename your CTE"},
                    ) from exc
                except PolicyIdentityUnresolvable as identity_exc:
                    raise HTTPException(status_code=403, detail=identity_exc.detail()) from identity_exc
                except PolicyError as exc:
                    _raise_user_sql_policy_error(exc, request.sql, conn, user, allowed)
                columns, rows, cutoff = arrow_rows(table, row_limit, result_bytes_cap)
                _executed_engine = "bigquery"
            else:
                # Performance fix: rewrite user SQL referencing BQ-remote tables
                # to a single ``bigquery_query()`` call so WHERE / projection /
                # LIMIT push into BQ via jobs.query (1-2 s) instead of falling
                # through DuckDB's ATTACH-catalog Storage Read API session over
                # the full table (often 70-150 s, fails with "Response too
                # large to return" on >100M-row sources). Helper returns the
                # original SQL unchanged when rewriting would be unsafe
                # (cross-source JOIN, no BQ tables referenced, double-wrap).
                #
                # This plans the push-down against ``request.sql`` — the
                # caller's ORIGINAL, unfiltered SQL. Fine for a query that
                # touches no policied table (the common case). When
                # ``policied_table_ids`` is non-empty, the resulting
                # ``execution_sql`` below is NEVER used to execute anything —
                # see the branch immediately below, which routes those
                # queries around this push-down entirely (§7.1: a
                # dollar-quoted ``bigquery_query()`` payload has no bind
                # mechanism, so ``$user_groups`` would either blow up with a
                # DuckDB parameter-count mismatch, or — when the policy needs
                # no bind value at all — nothing would raise and the
                # unfiltered result would silently ship with a 200).
                # ``did_rewrite`` is still meaningful on its own: it is True
                # only when EVERY table this query touches is
                # ``query_mode='remote'`` (``_bq_remote_execution_plan``'s own
                # cross-source bail, Skip 3) — exactly the condition under
                # which the policied branch below can run the whole query
                # directly against BigQuery.
                execution_sql, did_rewrite, _billing, _inner_sql = bq_routing.execution_plan()

                if did_rewrite and policied_table_ids:
                    # §7.1-§7.4: this query touches a policied
                    # ``query_mode='remote'`` table and is otherwise
                    # push-down-eligible. Never use the ``bigquery_query()``
                    # push-down above for it — run the whole query directly
                    # against the BQ jobs API instead, with the policy
                    # transpiled to BigQuery dialect and bound as named
                    # parameters (§7.2). Any failure past collision detection —
                    # building the query parameters, or the BQ job itself —
                    # becomes a table-scoped ``policy_error``; it NEVER falls
                    # back to the push-down or to an unfiltered execution
                    # (§17 — every failure denies).
                    try:
                        bq = get_bq_access()
                        table = _execute_policied_remote_bq(
                            request.sql,
                            user,
                            bq,
                            name_lookups=name_lookups,
                            labels=job_labels_for(user, "query"),
                            outer_limit=row_limit + 1,
                            expected_ids=policied_table_ids,
                            timeout_s=_remaining_deadline(timeout_s, _t0),
                        )
                    except PolicyNameCollision as exc:
                        raise HTTPException(
                            status_code=400,
                            detail={
                                "reason": "policy_name_collision",
                                "table": exc.table_id,
                                "fix": "rename your CTE",
                            },
                        ) from exc
                    except PolicyIdentityUnresolvable as identity_exc:
                        raise HTTPException(status_code=403, detail=identity_exc.detail()) from identity_exc
                    except PolicyError as exc:
                        _raise_user_sql_policy_error(exc, request.sql, conn, user, allowed)
                    columns, rows, cutoff = arrow_rows(table, row_limit, result_bytes_cap)
                    _executed_engine = "bigquery"
                else:
                    table = None
                    if did_rewrite:
                        _assert_service_bigquery_statement(user, _inner_sql)
                        _executed_engine = "bigquery"
                        try:
                            table, _bq_job_info = _run_service_pushdown(
                                _inner_sql,
                                user,
                                dry_run_set=dry_run_set,
                                outer_limit=row_limit + 1,
                                timeout_s=_remaining_deadline(timeout_s, _t0),
                            )
                        except BqAccessError as exc:
                            local_gate.enforce()
                            logger.warning(
                                "query_rewrite_fallback: user_id=%s — BigQuery rejected the "
                                "pushed-down statement (%s); retrying via ATTACH-catalog path",
                                user_id,
                                exc.kind,
                            )
                            _executed_engine = "duckdb"
                    else:
                        local_gate.enforce()
                        _assert_service_bigquery_rows(user, _bigquery_rows_in(_bq_referenced))
                        logger.debug(
                            "query_rewrite_skipped: user_id=%s — running original SQL via ATTACH-catalog path",
                            user_id,
                        )
                    if table is not None:
                        columns, rows, cutoff = arrow_rows(table, row_limit, result_bytes_cap)
                    else:
                        if policied_table_ids:
                            assert_policied_reads_unique(analytics, policied_table_ids, user)
                        _attach_remote_catalogs_if_referenced(analytics, request.sql, sql_lower, dry_run_set)
                        if policy_params:
                            rows, cutoff = cursor_rows(
                                analytics.execute(policy_rewritten_sql, policy_params), row_limit, result_bytes_cap
                            )
                        else:
                            rows, cutoff = cursor_rows(
                                analytics.execute(policy_rewritten_sql), row_limit, result_bytes_cap
                            )
                        columns = [desc[0] for desc in analytics.description] if analytics.description else []

            # Post-flight: bill the dry-run estimate against the user's daily
            # quota. Do this AFTER execute so a downstream failure (e.g. BQ
            # outage) doesn't strand the user with charged-but-unrun bytes.
            # Stays inside the `with quota.acquire(...)` block so the slot
            # release happens after record_bytes completes.
            if dry_run_set:
                total_bq_bytes = (
                    _bq_job_info.get("bytes_scanned")
                    if _passthrough is not None or _bq_job_info
                    else sum(b for _, _, b in dry_run_set)
                )
                if total_bq_bytes is None:
                    logger.info(
                        "BigQuery withheld byte statistics for job %s (user=%s); daily quota not charged",
                        _bq_job_info.get("bq_job_id"),
                        user_id,
                    )
                else:
                    try:
                        _build_quota_tracker().record_bytes(
                            user_id,
                            total_bq_bytes,
                        )
                    except Exception:
                        logger.warning("quota record_bytes failed for user=%s", user_id)
                    _maybe_charge_chat_session_bq_budget(http_request, total_bq_bytes)
        _steps.lap("execute_ms")

        # Convert to serializable types
        serializable_rows = []
        for row in rows:
            serializable_rows.append(
                [str(v) if v is not None and not isinstance(v, (int, float, bool, str)) else v for v in row]
            )
        _steps.lap("serialize_ms")
        # bytes_scanned from _dry_run_set (pinned to entry 0 after _bq_quota_and_cap_guard).
        # Computed before building the response so it can be surfaced to
        # REST/CLI/MCP consumers; ``None`` for local queries (no BQ tables).
        #
        # For a Databricks statement the number means something different —
        # bytes the warehouse RETURNED, not bytes it scanned, because the
        # Statement Execution API exposes no scan accounting. Surfaced anyway
        # (an analyst asking "how much did that move?" is better served by the
        # honest available number than by `null`), and the field's per-engine
        # meaning is spelled out in docs/DATA_SOURCES.md.
        if _passthrough is not None or _bq_job_info:
            _bytes_scanned = _bq_job_info.get("bytes_scanned")
            _bytes_scanned_basis = "job"
        else:
            _bytes_scanned = sum(b for _, _, b in _dry_run_set) if _dry_run_set else _dbx_bytes
            _bytes_scanned_basis = "dry_run" if _bytes_scanned is not None else None
        # Task 11 (§10): policied_table_ids (from the rewrite_sql call above)
        # discloses here as response.row_scope -- None unless this query
        # actually touched a policied table (empty list otherwise, or the
        # admin bypass, per rewrite_sql's own contract).
        response = QueryResponse(
            columns=columns,
            rows=serializable_rows,
            row_count=len(serializable_rows),
            bytes_scanned=_bytes_scanned,
            bytes_scanned_basis=_bytes_scanned_basis,
            row_scope=row_scope_payload(
                policied_table_ids, restricted=policy_restricted_tables(policied_table_ids, user, conn)
            ),
            **_query_truncation(cutoff, request.limit, row_ceiling, result_bytes_cap),
        )
        _steps.lap("access_ms")
        # Soft-enforce semantic check (consumption loop): the statement ran
        # and the rows are already in `response`, so nothing below can change
        # the answer -- only add a qualification to it. Placed AFTER execution
        # deliberately: enforcement is soft, so a pre-flight check would buy
        # nothing and would put a semantic-layer read on the latency path of
        # every query that was going to run anyway.
        #
        # `_executed_engine` is set by the branch that actually ran the
        # statement (see its declaration above), so `locally_executable`
        # means "the metric has an expression for the engine that produced
        # these numbers" rather than a guess from which tables were named.
        if semantic_advisory:
            try:
                from app.api.semantic_models import semantic_validation_for_query

                response.semantic_validation = semantic_validation_for_query(
                    request.sql, user, conn, target_engine=_executed_engine
                )
            except Exception as exc:
                logger.warning("semantic validation failed for query; returning the result without it: %s", exc)
            _steps.lap("validate_ms")
        # Determine action: remote when an external engine ran the statement
        # (BQ dry-run set non-empty, or a Databricks plan executed), local
        # otherwise. One audit action for both engines — the engine itself is
        # recoverable from the resource/table, and splitting it would break
        # every existing `query.remote` dashboard.
        _action = "query.remote" if (_dry_run_set or _dbx_plan is not None) else "query.local"
        _first_table = _first_table_from_sql(request.sql)
        _resource = (f"table:{_first_table}" if _first_table else "adhoc")[:256]
        _audit_params = {
            "sql_preview": (request.sql or "")[:200],
            "bytes_scanned": _bytes_scanned,
            "bytes_billed": None,
            "bq_job_id": None,
            "rows_returned": len(serializable_rows),
            "duration_ms": int((time.monotonic() - _t0) * 1000),
            **_steps.audit_params(),
        }
        if _passthrough is not None:
            _audit_params["credential"] = "delegated"
        if _rewritten_paths:
            _audit_params["rewritten_paths"] = len(_rewritten_paths)
        if _bq_job_info:
            _audit_params["bq_job_id"] = _bq_job_info.get("bq_job_id")
            _audit_params["bytes_billed"] = _bq_job_info.get("bytes_billed")
        try:
            audit_repo().log(
                user_id=_identity_for_audit(user)[0],
                action=_action,
                resource=_resource,
                params=with_data_app_slug(_audit_params, user),
                result="success",
                client_kind=client_kind_from_user(user),
            )
        except Exception:
            logger.exception("audit_log write failed for %s; continuing", _action)
        return QueryResult.of(response, _t0)
    except SourceAccessRefusal as refusal:
        if refusal.reason == "protected_in_source":
            from app.services.restricted_tables import annotate_source_refusal

            annotate_source_refusal(refusal, user, [str(r["id"]) for r in _bigquery_rows_in(_bq_referenced)], conn)
        _first_table = _first_table_from_sql(request.sql)
        _resource = (f"table:{_first_table}" if _first_table else "adhoc")[:256]
        try:
            audit_repo().log(
                user_id=_identity_for_audit(user)[0],
                action=_audit_action(dry_run, "query.remote"),
                resource=_resource,
                params=with_data_app_slug(
                    {
                        "sql_preview": (request.sql or "")[:200],
                        "error": refusal.reason,
                        **refusal.audit_fields(bound=_passthrough is not None),
                        **({"rewritten_paths": len(_rewritten_paths)} if _rewritten_paths else {}),
                        "duration_ms": int((time.monotonic() - _t0) * 1000),
                    },
                    user,
                ),
                result=f"error.{refusal.status_code}",
                client_kind=client_kind_from_user(user),
            )
        except Exception:
            logger.exception("audit_log write failed for query (refusal path); continuing")
        raise
    except HTTPException as exc:
        _audit_query_http_error(
            user,
            request.sql,
            exc,
            _t0,
            action="query.remote" if _dry_run_set else "query.local",
            dry_run=dry_run,
            delegated=_passthrough is not None,
        )
        raise
    except Exception as e:
        # If DuckDB raised "Table … does not exist" for a referenced name,
        # check whether that name belongs to a registry row in
        # `query_mode='materialized'` that hasn't yet been materialized in
        # this instance's analytics.duckdb. Materialized rows produce a
        # parquet at `${DATA_DIR}/extracts/<source>/data/<id>.parquet` but
        # the orchestrator is `_meta`-driven and only creates master views
        # for connectors that emit `_meta` rows — so on a fresh instance
        # (or before the first scheduler tick) the master view doesn't
        # exist yet and the operator gets a confusing "table does not
        # exist" with no path forward. Surface a materialize-aware hint
        # instead of DuckDB's bare error.
        msg = interrupted_reason() if isinstance(e, duckdb.InterruptException) else str(e)
        helpful = _materialized_hint_for_query_error(analytics, request.sql, msg, allowed) or (
            _table_swap_message(user, conn, msg)
        )
        msg = _query_error_for_caller(msg, allowed)
        if helpful is None:
            # Neither shape below hides or replaces DuckDB's own text — an
            # agent debugging its own SQL still needs the raw diagnostic
            # (including a `Candidate bindings:` list, when DuckDB gives
            # one). They only APPEND the one thing DuckDB never says: which
            # command resolves it. #1974's production finding: 27 failures
            # in one day on this tool, nearly all a guessed column name,
            # and DuckDB's own message either names an alias (never the
            # underlying table) or names no relation at all.
            _hint = column_not_found_hint(
                msg, request.sql, _visible_columns_for(user, conn)
            ) or unregistered_table_hint(msg)
            if _hint:
                helpful = f"Query error: {msg}\n\n{_hint}"
        _first_table = _first_table_from_sql(request.sql)
        _resource = (f"table:{_first_table}" if _first_table else "adhoc")[:256]
        _exc_params = {
            "sql_preview": (request.sql or "")[:200],
            "error": msg[:200],
            "duration_ms": int((time.monotonic() - _t0) * 1000),
        }
        if _passthrough is not None:
            _exc_params["credential"] = "delegated"
        try:
            audit_repo().log(
                user_id=_identity_for_audit(user)[0],
                action=_audit_action(dry_run, "query.remote" if _passthrough is not None else "query.local"),
                resource=_resource,
                params=with_data_app_slug(_exc_params, user),
                result="error.400",
                client_kind=client_kind_from_user(user),
            )
        except Exception:
            logger.exception("audit_log write failed for query (exception path); continuing")
        raise CategorizedHTTPException(
            400, helpful or f"Query error: {msg}", failure_category=execution_failure_category(e)
        ) from e
    finally:
        if _deadline is not None:
            _deadline.cancel()
        _release_analytics(analytics, loaded)


def _inputs_not_local() -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={
            "error": query_inputs.INPUTS_NOT_LOCAL,
            "message": "inputs can only be read by a statement that runs on the local engine, "
            "not by one that runs on a remote engine or reads internal tables",
        },
    )


def _release_analytics(analytics, loaded: list[str]) -> None:
    try:
        query_inputs.unregister(analytics, loaded)
    finally:
        analytics.close()


def query_timeout_s() -> float:
    try:
        value = float(get_value("query", "timeout_s", default=600))
    except (TypeError, ValueError):
        return 600.0
    return value if math.isfinite(value) and value > 0 else 600.0


@router.post("", response_model=QueryResponse | QueryDryRunResponse)
async def execute_query(
    request: QueryRequest,
    http_request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Execute SQL against the server analytics DuckDB.

    The statement runs on the anyio thread pool, never on the event loop:
    ``analytics.execute(sql)`` blocks for the whole statement (including the
    full BQ jobs.query wait when a referenced view resolves through the BQ
    extension), and holding the single uvicorn event loop that long would
    freeze every other request (UI, /api/health, auth). See PR #188's
    CHANGELOG entry for the Tier 1 event-loop unblocking rollout.

    While the statement runs, the event loop watches the connection: when
    the client disconnects, the statement is interrupted instead of running
    on to ``query.timeout_s`` for nobody. A data-app statement that enters the
    shared query cache's single flight is never interrupted this way, because
    other callers may join it and wait for the same result.

    The body lives in :func:`run_catalog_query`, which the artifacts
    live-data runner calls too.

    ``dry_run: true`` answers what a real run would do instead of doing it:
    the same checks run, nothing executes, and the response
    (``QueryDryRunResponse``) names the engine, the BigQuery scan estimate,
    whether the scan cap would refuse the statement, and the statement as it
    would be sent. A statement a real run refuses is refused the same way.
    ``rewritten_sql`` is withheld when a table the statement touches carries
    an access policy.
    """
    cancellation = QueryCancellation()
    watcher = asyncio.ensure_future(_cancel_when_client_disconnects(http_request, cancellation))
    try:
        return await run_in_threadpool(_serialized_query_response, request, http_request, user, conn, cancellation)
    finally:
        watcher.cancel()
        cancellation.close()


async def _cancel_when_client_disconnects(http_request: Request, cancellation: QueryCancellation) -> None:
    try:
        while (await http_request.receive())["type"] != "http.disconnect":
            pass
    except Exception:
        logger.warning("query: lost track of the client connection; the statement runs to its deadline", exc_info=True)
        return
    cancellation.cancel()


def _serialized_query_response(
    request: QueryRequest,
    http_request: Request,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    cancellation: QueryCancellation,
) -> AgnesJSONResponse:
    adapter = _query_response_adapter()
    with request_memo():
        body = adapter.validate_python(_execute_query(request, http_request, user, conn, cancellation))
    return AgnesJSONResponse(adapter.dump_python(body, mode="json", by_alias=True))


@functools.cache
def _query_response_adapter() -> TypeAdapter:
    return TypeAdapter(QueryResponse | QueryDryRunResponse)


def _execute_query(
    request: QueryRequest,
    http_request: Request,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    cancellation: QueryCancellation,
) -> QueryResponse | QueryDryRunResponse:
    _gate_channel_data_use(user, request.sql)

    def execute() -> QueryResult:
        return run_catalog_query(
            request.sql,
            user=user,
            max_rows=request.limit,
            timeout_s=query_timeout_s(),
            http_request=http_request,
            conn=conn,
            dry_run=request.dry_run,
        )

    def execute_unshared() -> QueryResult:
        with cancelled_by(cancellation):
            return execute()

    app_scope = None if request.dry_run else app_query_cache.app_scope(user, http_request)
    if app_scope is None:
        result = execute_unshared()
    else:
        result = app_query_cache.run_for_app(
            request.sql, request.limit, app_scope, execute, solo=execute_unshared, row_ceiling=_max_query_rows()
        )
    if result.dry_run_report is not None:
        return result.dry_run_report
    _record_channel_data_call(user, request.sql, len(result.rows))
    return QueryResponse(
        columns=result.columns,
        rows=result.rows,
        row_count=len(result.rows),
        truncated=result.truncated,
        truncated_reason=result.truncated_reason,
        truncated_limit=result.truncated_limit,
        bytes_scanned=result.bytes_scanned,
        bytes_scanned_basis=result.bytes_scanned_basis,
        row_scope=result.row_scope,
        semantic_validation=result.semantic_validation,
    )


def _gate_channel_data_use(user: object, sql: str) -> None:
    from src.chat_channels.guard_rail_gate import gate_data_tool

    gate_data_tool(user, "query", {"sql": sql}, description="A SQL query over the tables this member can read.")


def _record_channel_data_call(user: object, sql: str, row_count: int) -> None:
    from app.auth.session_principal import ChannelPrincipal

    if not isinstance(user, ChannelPrincipal):
        return
    try:
        from src.chat_channels.contributions import record_data_call
        from src.repositories import chat_channel_repo

        channel = chat_channel_repo().get_channel(user.channel_id)
        if channel is not None:
            record_data_call(
                channel,
                turn_id=user.turn_id,
                actor_user_id=user.actor_user_id,
                tool="query",
                arguments={"sql": sql},
                result=f"{row_count} rows",
            )
    except Exception:
        logger.warning("channel data use not recorded for turn %s", user.turn_id, exc_info=True)


def _materialized_hint_for_query_error(
    analytics: duckdb.DuckDBPyConnection,
    sql: str,
    error_msg: str,
    allowed,
) -> str | None:
    # Cheap fast-path — only inspect the registry when DuckDB's error
    # actually mentions a missing table. Avoids registry round-trip on
    # every parse/cast/permission failure.
    el = error_msg.lower()
    if "does not exist" not in el and "table with name" not in el:
        return None
    try:
        repo = table_registry_repo()
        rows = repo.list_all()
    except Exception:
        # Registry read failed for whatever reason — don't compound the
        # error response by hiding the original DuckDB message.
        return None
    if allowed is not None:
        allowed_ids = set(allowed)
        rows = [r for r in rows if r.get("id") in allowed_ids]
    try:
        queryable = _relations_in_query_scope(analytics)
    except Exception:
        return None
    rows = [r for r in rows if view_name_for_registry_row(r).lower() not in queryable]
    missing = (missing_table_name(error_msg) or "").lower()
    for r in rows:
        if (r.get("query_mode") or "") != "materialized":
            continue
        # Match by id or by name; either could appear in the SQL.
        candidates = {r.get("id"), r.get("name")}
        for cand in candidates:
            if not cand:
                continue
            if _failed_statement_names(str(cand).lower(), missing, sql):
                return _build_materialized_hint(r)
    for r in rows:
        if missing and missing in _registry_row_names(r):
            return _table_not_ready_message(r)
    return None


def _failed_statement_names(candidate: str, missing: str, sql: str) -> bool:
    if missing:
        return candidate in {missing, missing.rsplit(".", 1)[-1]}
    return re.search(r"\b" + re.escape(candidate) + r"\b", _mask_sql_noise(sql).lower()) is not None


def _relations_in_query_scope(analytics: duckdb.DuckDBPyConnection) -> set[str]:
    listed = analytics.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_catalog = current_database() AND table_schema = current_schema()"
    ).fetchall()
    return {name.lower() for (name,) in listed}


def _registry_row_names(row: dict) -> set[str]:
    names = {row.get("id"), row.get("name")}
    if row.get("name"):
        names.add(view_name_for_registry_row(row))
    return {str(name).lower() for name in names if name}


def _table_not_ready_message(row: dict) -> str:
    return (
        f"Table {row.get('id')!r} is registered but not ready to query yet: its data has not reached the query views. "
        "Try again shortly; if this persists, an admin can check its sync."
    )


_MISSING_FILE_ERRORS = (
    ('IO Error: No files found that match the pattern "', ""),
    ('IO Error: Cannot open file "', ": No such file or directory"),
)
_COLLECTION_TABLE_RE = re.compile(r"collection_(col_[0-9a-f]+)_")
_UNFINISHED_FILE_STATUSES = ("pending", "processing")
_REBUILD_SCAN_LIMIT = 2000


def _missing_parquet_table(error_msg: str) -> str | None:
    for opening, closing in _MISSING_FILE_ERRORS:
        if not error_msg.startswith(opening):
            continue
        path, quote, rest = error_msg[len(opening) :].partition('"')
        if quote and path.endswith(".parquet") and rest.startswith(closing):
            return path.replace("\\", "/").rsplit("/", 1)[-1][: -len(".parquet")] or None
    return None


def _table_swap_message(user, sys_conn, error_msg: str) -> str | None:
    missing_file = _missing_parquet_table(error_msg)
    if missing_file:
        return (
            f"Table {missing_file!r} is not ready to query yet: its data file is being replaced or is "
            "missing. Try again shortly; if this persists, an admin can check its sync."
        )
    missing = missing_table_name(error_msg)
    return _collection_table_not_ready(user, sys_conn, missing) if missing else None


def _collection_table_not_ready(user, sys_conn, written: str) -> str | None:
    table = written.rsplit(".", 1)[-1].strip('"').lower()
    owner = _COLLECTION_TABLE_RE.match(table)
    if owner is None:
        return None
    collection_id = owner.group(1)
    from app.auth.access import accessible_collection_ids
    from src.ingest.tabular import file_id_suffix
    from src.repositories import corpus_files_repo, file_corpora_repo
    from src.sharepoint_access.scope import read_scope_for_request

    try:
        reachable = accessible_collection_ids(user, sys_conn)
        if reachable is not None and collection_id not in reachable:
            return None
        if file_corpora_repo().get(collection_id) is None:
            return None
        scope = read_scope_for_request(user)
        unfinished = [
            file_id_suffix(str(row.get("id") or ""))
            for status in _UNFINISHED_FILE_STATUSES
            for row in corpus_files_repo().list_for_corpus(
                collection_id, status=status, scope=scope, limit=_REBUILD_SCAN_LIMIT, order="newest"
            )
        ]
    except Exception:
        logger.warning("collection ingest state lookup failed for %s", collection_id, exc_info=True)
        return None
    if not any(suffix and table.endswith(f"_{suffix}") for suffix in unfinished):
        return None
    return (
        f"Table {table!r} is not ready to query yet: its file is being processed again. "
        "Try again shortly; if this persists, check the file's status in the collection."
    )


def _query_error_for_caller(error_msg: str, allowed) -> str:
    return error_msg if allowed is None else without_catalog_suggestion(error_msg)


def _build_materialized_hint(row: dict) -> str:
    """Format the user-facing hint for a materialized row that's not yet
    queryable. Includes the table id, the bucket/source_table when the
    row carries them, and concrete operator next steps."""
    tid = row.get("id") or row.get("name") or "<unknown>"
    bucket = row.get("bucket")
    source_table = row.get("source_table")
    direct_hint = ""
    if bucket and source_table:
        # BigQuery: `bq."dataset"."table"`; Keboola: `kbc."bucket"."table"`.
        # Pick the alias by source_type so the hint is copy-pasteable.
        alias = "bq" if (row.get("source_type") or "") == "bigquery" else "kbc"
        # Not executed — a copy-pasteable hint. Routed through quote_ident anyway
        # so the suggestion stays valid SQL when a name contains a quote, and
        # through normalize_source_table so a row registered by the pre-fix
        # wizard (full `<bucket>.<table>` in source_table) does not suggest
        # `kbc."in.c-main"."in.c-main.orders"` — a table that does not exist, so
        # the analyst who copies it gets an error instead of data
        # (Devin Review on #1189).
        from connectors.keboola.storage_api import normalize_source_table

        bare = normalize_source_table(bucket, source_table)
        direct_hint = f" or query the source directly via {alias}.{quote_ident(bucket)}.{quote_ident(bare)}"
    return (
        f"Table {tid!r} is registered as query_mode='materialized' but is "
        f"not yet materialized in this instance's analytics views. Run "
        f"`agnes pull` (or wait for the scheduler tick / hit POST "
        f"/api/sync/trigger) to materialize the parquet"
        f"{direct_hint}."
    )


# `_bq_row_target` now lives in `connectors/bigquery/access.py` — the
# metadata paths (schema / sample / catalog refresh) need the identical
# answer, and the two families resolving a row differently is exactly the
# split that consolidation closes. Re-exported here so this module's call
# sites and their tests keep their existing name.
from connectors.bigquery.access import bq_row_target as _bq_row_target


def _bq_path_admin(user, sys_conn=None) -> bool:
    return is_unrestricted_admin(user, sys_conn)


def _allowed_tables_for_gates(user, conn):
    allowed = get_accessible_tables(user, conn, reuse_in_refresh=True)
    if allowed is not None or not isinstance(user, dict):
        return allowed
    from app.auth.elevation import elevation_paused
    from src.rbac import _hidden_derived_ids

    user_id = user.get("id") or ""
    if not user_id or not elevation_paused(user_id):
        return allowed
    rows = table_registry_repo().list_all()
    hidden = _hidden_derived_ids(user_id, rows)
    return [row["id"] for row in rows if row["id"] not in hidden]


def _refuse_blocked_bq_path(user, sql: str, sys_conn, blocked: dict) -> NoReturn:
    _assert_service_catalog_names(user, sql, sys_conn)
    raise HTTPException(status_code=403, detail=blocked)


def _bq_guardrail_projects() -> tuple[str, str]:
    try:
        bq = get_bq_access()
        data_project = (bq.projects.data or "").strip()
        billing_project = (bq.projects.billing or "").strip() or data_project
    except Exception:
        data_project = ""
        billing_project = ""
    return data_project, billing_project


def _raise_user_sql_policy_error(exc: PolicyError, sql: str, sys_conn, user, allowed) -> NoReturn:
    if allowed is None or exc.table_id in set(allowed):
        raise HTTPException(status_code=500, detail={"reason": "policy_error", "table": exc.table_id})
    data_project, billing_project = _bq_guardrail_projects()
    blocked, _ = _bq_physical_reference_block(
        sql, table_registry_repo(), set(allowed), data_project=data_project, billing_project=billing_project
    )
    if blocked is not None:
        _refuse_blocked_bq_path(user, sql, sys_conn, blocked)
    raise HTTPException(status_code=500, detail={"reason": "policy_error"})


def _assert_service_catalog_names(user, sql: str, sys_conn=None) -> None:
    from src.source_access.catalog_names import assert_catalog_names_only

    assert_catalog_names_only(user, sql, admin=_bq_path_admin(user, sys_conn))


def _rewrite_registered_bq_paths(user, sql: str, sys_conn=None) -> tuple[str, dict[str, str]]:
    from src.source_access.catalog_names import rewrite_registered_paths

    return rewrite_registered_paths(user, sql, is_admin=lambda: _bq_path_admin(user, sys_conn))


def _bq_guardrail_inputs(
    sql: str,
    sql_lower: str,
    sys_conn: duckdb.DuckDBPyConnection,
    user: dict,
    allowed: list | None,
    referenced: list | None = None,
):
    """Two-pass scan over user SQL for the upcoming BQ guardrail + RBAC patch.

    Returns a tuple `(dry_run_set, name_lookups, blocked_bq_path)`:

    - `dry_run_set` is a list of `(bucket, source_table, est_bytes)` triples
      identifying every BigQuery row the request will scan. The caller dry-runs
      the rewritten user SQL once and distributes the total here for quota
      bookkeeping.

    - `name_lookups` is a list of
      `(registered_name, dataset, table, project_or_None)` tuples, only the
      bare-name matches from pass 1, NOT the direct `bq."<ds>"."<tbl>"`
      matches. Issue #171 fix: the cap-guard rewrites these name →
      ``\\`<project>.<dataset>.<table>\\``` when building the BQ-native SQL
      for dry-run, so partition pruning + column projection + predicate
      pushdown all engage. The dataset/table/project come from the row's
      `bq_fqn` when set (v51, issue #343) and from the configured project +
      `bucket` + `source_table` otherwise; a `None` project means "use the
      configured data project".

    - `blocked_bq_path` is a structured-detail dict for the caller to raise
      HTTPException(403) with, when user SQL contains a direct
      `bq."<ds>"."<tbl>"` reference that either points at an unregistered
      path (`bq_path_not_registered`) or registered but the caller has no
      grant on the registered name (`bq_path_access_denied`). None when the
      RBAC check passes.
    """
    repo = table_registry_repo()

    # 1. Bare-name pass: look up registered remote-BQ names that appear in
    # the user SQL as word-boundary tokens. Reuses the same regex shape as
    # the existing forbidden-table loop above.
    #
    # `accessible_set` comes from `get_accessible_tables()` which returns
    # `resource_grants.resource_id` values — i.e. table registry IDs, NOT
    # display names. Devin Review iter #3 caught the mismatch: when
    # `id != name` (e.g. id="bq.finance.ue", name="ue"), legitimate
    # accessible rows were skipped, under-counting dry-run bytes for the
    # cost cap. The user SQL still references the display `name` (that's
    # what shows in `agnes catalog`), so the regex match below uses `name`,
    # but the access gate uses `id`.
    dry_run: list = []
    name_lookups: list = []
    seen_paths: set = set()
    reads_ungranted_row = False
    accessible_set = set(allowed) if allowed is not None else None
    # Issue #201: mask backtick segments so a registered bare name like
    # `unit_economics` doesn't false-positive on a user-supplied full
    # backtick path `<project>.<dataset>.unit_economics`. The full-path
    # pass below registry-gates those properly.
    bigquery_reads = _bigquery_name_reading(sql_lower)
    bq_rows = list(repo.list_by_source("bigquery"))
    for r in bq_rows:
        if (r.get("query_mode") or "") != "remote":
            continue
        bucket = r.get("bucket")
        source_table = r.get("source_table")
        name = r.get("name")
        row_id = r.get("id")
        if not (bucket and source_table and name and row_id):
            continue
        if accessible_set is not None and row_id not in accessible_set:
            # Forbidden-table loop above will have rejected the request
            # before we get here. Defensive skip.
            reads_ungranted_row = reads_ungranted_row or bigquery_reads(str(name).lower())
            continue
        # Issue #1322: a bare `\bname\b` match also fires on the keyword
        # half of ORDER BY / GROUP BY / PARTITION BY when a registered
        # table is named after one of those keywords (e.g. `order`), which
        # then corrupts the rewriter's substitution downstream. Reuse the
        # same compiled pattern the RBAC name guards use — it already
        # suppresses a name immediately followed by " by" via a negative
        # lookahead, since no real reference can occupy that position
        # (DuckDB/BQ both reject a bare `by` as an identifier).
        if bigquery_reads(str(name).lower()):
            key = (bucket.lower(), source_table.lower())
            if key not in seen_paths:
                seen_paths.add(key)
                dry_run.append((bucket, source_table, 0))  # bytes filled at dry-run
            # Record the (name, dataset, table, project) mapping separately so
            # the cap-guard's SQL rewriter can find every occurrence, even if
            # the user references the same physical table under two registered
            # names (rare but possible: aliased catalog rows). The physical
            # target comes from ``bq_fqn`` when set, so a cross-project row is
            # dry-run against the table it actually reads. ``dry_run`` above
            # keeps the registry ``bucket``/``source_table``: those are
            # identity keys for the metadata cache, not a BQ path.
            ds, tbl, row_project = _bq_row_target(r)
            name_lookups.append((str(name), ds, tbl, row_project))
            if referenced is not None:
                referenced.append(r)

    # 2. Direct bq.<ds>.<tbl> pass: every match must point at a registered
    # row. Run BEFORE adding to dry_run so unregistered paths fail-fast.
    # A restricted principal (co-session / agent-session) is NEVER admin,
    # even when its owner is — resolving the owner's id here and calling
    # is_user_admin would reintroduce exactly the admin-inheritance bug the
    # AgentPrincipal design forbids (this is the "no admin short-circuit"
    # invariant, not an audit-identity question — do not route this through
    # _identity_for_audit). Mirrors the same PRINCIPAL_TYPES guard in
    # _run_internal_query / v2_sample.py.
    is_admin, accessible_set = _direct_path_caller(user, sys_conn, allowed)
    data_project, billing_project = _bq_guardrail_projects()
    # Comment-masked, for the reason spelled out in `_kbc_guardrail_inputs`:
    # a comment between segments is whitespace to DuckDB but invisible to
    # `BQ_PATH`, so a raw-text scan let `bq/*x*/."ds"."tbl"` reach BigQuery
    # with neither the registry check below nor a dry-run cost estimate.
    for m in BQ_PATH.finditer(_mask_comments_for_path_scan(sql)):
        bucket_raw = m.group(1).strip('"')
        source_table_raw = m.group(2).strip('"')
        row, detail = _bq_path_resolution(
            bucket_raw,
            source_table_raw,
            rows=bq_rows,
            repo=repo,
            is_admin=is_admin,
            accessible_set=accessible_set,
            data_project=data_project,
        )
        if detail is not None:
            return [], [], detail
        # Add to dry-run set if not already covered by bare-name pass.
        if referenced is not None:
            referenced.append(row)
        bucket = row["bucket"]
        source_table = row["source_table"]
        if bucket and source_table:
            key = (bucket.lower(), source_table.lower())
            if key not in seen_paths:
                seen_paths.add(key)
                dry_run.append((bucket, source_table, 0))

    # 3. Full backtick path `<project>.<dataset>.<table>` pass (issue #201).
    # Pre-#201 these bypassed Agnes RBAC entirely — only the configured
    # service account scope limited which tables a user could reach. Gate
    # them identically to the `bq.<ds>.<tbl>` pass: must match the
    # configured data project, must point at a registered row, and the
    # caller must hold a grant on that row's id (admin bypasses the grant
    # check but still requires registration + project match).
    #
    # Lazy `get_bq_access()` import via the module-level alias so tests
    # can monkeypatch a fake. When BQ isn't configured (no data project),
    # fall through silently — full backtick paths can't possibly resolve
    # against this instance, so leave them to BQ to reject if a query
    # somehow makes it through.
    if data_project:
        for m in _BACKTICK_FULL_PATH.finditer(sql):
            proj, ds, tbl = m.group(1), m.group(2), m.group(3)
            if proj.lower() != data_project.lower():
                return (
                    [],
                    [],
                    {
                        "reason": "bq_path_cross_project",
                        "path": f"`{proj}.{ds}.{tbl}`",
                        "expected_project": data_project,
                        "hint": (
                            "--remote queries can only reference tables in the "
                            "configured BigQuery data project. Register "
                            "cross-project tables via `agnes admin "
                            "register-table` if needed."
                        ),
                    },
                )
            row = repo.find_by_bq_path(ds, tbl)
            if row is None:
                return (
                    [],
                    [],
                    {
                        "reason": "bq_path_not_registered",
                        "path": f"`{proj}.{ds}.{tbl}`",
                        "hint": (
                            "Direct BigQuery paths must point to a registered "
                            "table. Register via `agnes admin register-table` "
                            "or use the registered name from `agnes catalog`."
                        ),
                    },
                )
            if not is_admin:
                if accessible_set is None or row["id"] not in accessible_set:
                    row = _bq_granted_row_reaching(bq_rows, accessible_set, proj, ds, tbl, data_project)
                if row is None:
                    return (
                        [],
                        [],
                        {
                            "reason": "bq_path_access_denied",
                            "path": f"`{proj}.{ds}.{tbl}`",
                        },
                    )
                policied = _bq_policied_target(bq_rows, accessible_set, proj, ds, tbl, data_project)
                if policied is not None:
                    return [], [], _bq_path_policied(f"`{proj}.{ds}.{tbl}`", policied, "the direct path")
            else:
                _note_bypassed_policy(r for r in bq_rows if _bq_row_reached(r, proj, ds, tbl, data_project))
            if referenced is not None:
                referenced.append(row)
            bucket = row["bucket"]
            source_table = row["source_table"]
            if bucket and source_table:
                key = (bucket.lower(), source_table.lower())
                if key not in seen_paths:
                    seen_paths.add(key)
                    dry_run.append((bucket, source_table, 0))

    if (dry_run or reads_ungranted_row) and not is_admin:
        blocked, reached = _bq_physical_reference_block(
            sql,
            repo,
            accessible_set,
            data_project=data_project,
            billing_project=billing_project,
        )
        if blocked is not None:
            return [], [], blocked
        for row in reached:
            bucket = row.get("bucket")
            source_table = row.get("source_table")
            if bucket and source_table and (bucket.lower(), source_table.lower()) not in seen_paths:
                seen_paths.add((bucket.lower(), source_table.lower()))
                dry_run.append((bucket, source_table, 0))

    return dry_run, name_lookups, None


def _bq_path_resolution(
    bucket_raw: str,
    source_table_raw: str,
    *,
    rows,
    repo,
    is_admin: bool,
    accessible_set,
    data_project: str,
) -> tuple[dict | None, dict | None]:
    row = repo.find_by_bq_path(bucket_raw, source_table_raw)
    if row is None:
        return None, {
            "reason": "bq_path_not_registered",
            "path": f"bq.{quote_ident(bucket_raw)}.{quote_ident(source_table_raw)}",
            "hint": (
                "Direct bq.* references must point to a registered table. "
                "Register via `agnes admin register-table` or use the "
                "registered name from `agnes catalog`."
            ),
        }
    if is_admin:
        _note_bypassed_policy(
            r for r in rows if _bq_row_reached(r, data_project, bucket_raw, source_table_raw, data_project)
        )
        return row, None
    granted_ids = accessible_set or set()
    row = _bq_granted_row_reaching(rows, granted_ids, data_project, bucket_raw, source_table_raw, data_project)
    if row is None:
        return None, {
            "reason": "bq_path_access_denied",
            "path": f"bq.{quote_ident(bucket_raw)}.{quote_ident(source_table_raw)}",
        }
    policied = _bq_policied_target(rows, granted_ids, data_project, bucket_raw, source_table_raw, data_project)
    if policied is not None:
        return None, _bq_path_policied(
            f"bq.{quote_ident(bucket_raw)}.{quote_ident(source_table_raw)}",
            policied,
            "the direct bq.* path",
        )
    return row, None


def _bq_path_refusal(
    dataset: str,
    table: str,
    *,
    rows,
    repo,
    is_admin: bool,
    accessible_set,
    data_project: str | None = None,
) -> dict | None:
    if data_project is None:
        data_project = _bq_guardrail_projects()[0]
    return _bq_path_resolution(
        dataset,
        table,
        rows=rows,
        repo=repo,
        is_admin=is_admin,
        accessible_set=accessible_set,
        data_project=data_project,
    )[1]


_BQ_REGISTERED_SENTINEL = re.compile(r"__agnes_registered_(\d+)")
_BQ_PATH_SENTINEL = "`__agnes_registered_path`"


def _bq_physical_reference_block(
    sql: str,
    repo,
    accessible_set: set | None,
    *,
    data_project: str,
    billing_project: str,
) -> tuple[dict | None, list[dict]]:
    import sqlglot
    from sqlglot import exp

    remote_rows = [
        r
        for r in repo.list_by_source("bigquery")
        if (r.get("query_mode") or "") == "remote" and r.get("bucket") and r.get("source_table") and r.get("name")
    ]
    by_name: dict[str, dict] = {}
    for r in remote_rows:
        by_name[str(r["name"]).lower()] = r
    named_rows = list(by_name.values())
    sentinels = {str(r["name"]).lower(): f"`__agnes_registered_{i}`" for i, r in enumerate(named_rows)}
    vetted = rewrite_bare_names(sql, sentinels, dialect="bigquery") if sentinels else sql
    vetted = BQ_PATH.sub(_BQ_PATH_SENTINEL, vetted)

    try:
        statements = [s for s in sqlglot.parse(vetted, read="bigquery") if s is not None]
    except Exception:
        statements = []
    if len(statements) != 1:
        return (
            {
                "reason": "bq_statement_unverifiable",
                "hint": (
                    f"{get_instance_brand_short()} could not read which BigQuery tables this statement names, so it does not send it to "
                    "BigQuery. Rewrite it as a single standard-SQL SELECT over registered tables from "
                    "`agnes catalog`."
                ),
            },
            [],
        )

    _, pushed_down, _, _ = _bq_remote_execution_plan(sql, None)
    granted = accessible_set or set()
    reached: list[dict] = []
    all_bq_rows = list(repo.list_by_source("bigquery"))
    for table in statements[0].find_all(exp.Table):
        spelled = table.sql(dialect="bigquery")
        if isinstance(table.this, exp.Func):
            return (
                {
                    "reason": "bq_path_not_registered",
                    "path": spelled,
                    "hint": f"Table functions are not available through {get_instance_brand_short()}; query a registered table instead.",
                },
                [],
            )
        parts = [str(p.name) for p in table.parts]
        if len(parts) == 1:
            sentinel = _BQ_REGISTERED_SENTINEL.fullmatch(parts[0])
            if sentinel is None:
                continue
            row = named_rows[int(sentinel.group(1))]
            if str(row.get("id")) not in granted:
                return {"reason": "bq_path_access_denied", "path": row["name"]}, []
            continue
        if not pushed_down and len(parts) in (2, 3) and parts[-2].lower() in _PLAIN_SCHEMAS:
            continue
        if len(parts) > 3 or any("*" in p or ":" in p or not p for p in parts):
            return _bq_not_registered(spelled), []
        project, dataset, name = parts if len(parts) == 3 else [billing_project, *parts]
        matches = [r for r in all_bq_rows if _bq_row_reached(r, project, dataset, name, data_project)]
        if not matches:
            return _bq_not_registered(spelled), []
        if not any(str(r.get("id")) in granted for r in matches):
            return {"reason": "bq_path_access_denied", "path": spelled}, []
        policied = _bq_policied_target(matches, granted, project, dataset, name, data_project)
        if policied is not None:
            return _bq_path_policied(spelled, policied, "the direct path"), []
        reached.extend(matches)
    return None, reached


def _bq_not_registered(spelled: str) -> dict:
    return {
        "reason": "bq_path_not_registered",
        "path": spelled,
        "hint": (
            "Direct BigQuery paths must point to a registered table you have access to. "
            "Use the registered name from `agnes catalog`."
        ),
    }


def _bq_granted_row_reaching(
    rows: list[dict],
    granted: set | None,
    project: str,
    dataset: str,
    table: str,
    data_project: str,
    *,
    policied: bool = False,
) -> dict | None:
    granted_ids = {str(g) for g in granted or ()}
    return next(
        (
            r
            for r in rows
            if str(r.get("id")) in granted_ids
            and (not policied or r.get("access_policy_sql"))
            and _bq_row_reached(r, project, dataset, table, data_project)
        ),
        None,
    )


def _bq_policied_target(
    rows: list[dict],
    granted: set | None,
    project: str,
    dataset: str,
    table: str,
    data_project: str,
) -> dict | None:
    reached = [r for r in rows if _bq_row_reached(r, project, dataset, table, data_project)]
    if not any(r.get("access_policy_sql") for r in reached):
        return None
    return _bq_granted_row_reaching(
        reached, granted, project, dataset, table, data_project, policied=True
    ) or _bq_granted_row_reaching(reached, granted, project, dataset, table, data_project)


def _note_bypassed_policy(rows) -> None:
    from src.audit_context import note_admin_bypass

    note_admin_bypass(tables=[str(r["id"]) for r in rows if r and r.get("access_policy_sql") and r.get("id")])


def _bq_path_policied(path: str, row: dict, spelled_as: str) -> dict:
    return {
        "reason": "bq_path_policied",
        "path": path,
        "registered_as": row["name"],
        "hint": (
            "This BigQuery table carries an access policy, which is enforced under its registered "
            f"name. Query {row['name']!r} instead of {spelled_as}."
        ),
    }


def _bq_row_reached(row: dict, project: str, dataset: str, table: str, data_project: str) -> bool:
    row_dataset, row_table, row_project = _bq_row_target(row)
    return (
        (row_project or data_project).lower() == project.lower()
        and (row_dataset or "").lower() == dataset.lower()
        and (row_table or "").lower() == table.lower()
    )


# ---------------------------------------------------------------------------
# Databricks remote execution (phase 2)
# ---------------------------------------------------------------------------


def _databricks_remote_cap_bytes() -> int:
    """Cap on the RESULT bytes an interactive Databricks statement may return.

    Deliberately a different number — and a different meaning — from BigQuery's
    ``bq_max_scan_bytes``. BigQuery's cap is on bytes *scanned*, checked before
    the query runs, because a dry-run can price it. Databricks has no dry-run,
    so this caps what the warehouse is allowed to hand back (the API's
    ``byte_limit``) and the statement is refused if it hits the cap. 1 GiB of
    *returned* result is already far past what an interactive answer needs;
    bulk volume belongs in a materialized row.
    """
    raw = get_value("data_source", "databricks", "max_bytes_per_remote_query", default=1_073_741_824)
    try:
        return int(raw) if raw is not None else 1_073_741_824
    except (TypeError, ValueError):
        return 1_073_741_824


def _databricks_statement_timeout_s() -> float:
    """Client-side deadline for an interactive statement.

    Shorter than the materialize path's ``statement_timeout_seconds`` because a
    human is waiting on this one: past a couple of minutes the right answer is
    "register it as materialized", not a longer spinner.
    """
    raw = get_value("data_source", "databricks", "remote_query_timeout_seconds", default=120)
    try:
        t = float(raw) if raw is not None else 120.0
    except (TypeError, ValueError):
        return 120.0
    return t if t > 0 else 120.0


def _caller_is_unrestricted_admin(user, sys_conn) -> bool:
    """Admin *for the purposes of a direct-path bypass* — never inherited.

    A restricted principal (agent-session) is NEVER admin, even
    when its owner is: resolving the owner and asking ``is_user_admin`` would
    reintroduce exactly the admin-inheritance the AgentPrincipal design
    forbids. And a full admin on a ``surface='stack'`` PAT is not admin here
    either (v106) — otherwise they could reach an out-of-stack table through a
    direct path while the bare-name pass correctly stack-scopes them.

    Extracted from ``_bq_guardrail_inputs``'s inline logic so the Databricks
    gate cannot drift from the BigQuery one.
    """
    return is_unrestricted_admin(user, sys_conn)


def _direct_path_caller(user, sys_conn, allowed) -> tuple[bool, set | None]:
    from app.auth.super_admin import holds_full_data_access

    accessible = set(allowed) if allowed is not None else None
    if not _caller_is_unrestricted_admin(user, sys_conn):
        return False, accessible
    if holds_full_data_access(str(user.get("id") or "")):
        return True, accessible
    from src.repositories import table_registry_repo

    return False, {row["id"] for row in table_registry_repo().list_all()}


def _policied_row_over_physical_source(
    repo,
    *,
    source_type: str,
    bucket: str,
    source_table: str,
):
    """The registry row carrying an access policy over this physical
    source, if any — the reason an engine-qualified path must be refused.

    ``rewrite_sql`` substitutes policied tables by registry NAME (§5.2), and
    an ``sf."SCHEMA"."TABLE"`` / ``bq."ds"."tbl"`` reference names the
    PHYSICAL source instead, so the rewrite never fires for it and the
    policy simply does not apply. Each engine's gate below already proves
    the path is registered and that the caller holds a grant on the row it
    resolved to — neither of which says anything about a policy, and the
    row it resolves to need not even be the policied one when a source is
    registered twice. Fail closed and send the caller to the registered
    name, where enforcement lives.

    Scans ``list_by_source`` (both backends implement it) rather than
    adding a repository lookup, matching the existing ``sf.*`` gate's own
    scan; the registry is bounded by an instance's table count.

    Matches on ``(bucket, source_table)`` only, which is what both gates
    already resolve a path with. A BigQuery row registered with ONLY
    ``bq_fqn`` and no bucket/source_table is invisible here — but also to
    ``find_by_bq_path``, so such a path is refused one step earlier as
    unregistered. The shape this cannot see — a policied ``bq_fqn``-only row
    beside an unpolicied bucket/source_table row for the same table — is now
    refused where it is created rather than where it is read: the twin check
    resolves both rows to one canonical physical identifier (issue #2147,
    ``admin._canonical_physical_identifiers``), so the pair can no longer be
    registered.
    """
    bucket_l = (bucket or "").lower()
    table_l = (source_table or "").lower()
    if not bucket_l or not table_l:
        return None
    for row in repo.list_by_source(source_type):
        if not row.get("access_policy_sql"):
            continue
        if (row.get("bucket") or "").lower() == bucket_l and (row.get("source_table") or "").lower() == table_l:
            return row
    return None


def _ungranted(row: dict | None, accessible: set | None) -> bool:
    return row is not None and (accessible is None or str(row.get("id")) not in {str(a) for a in accessible})


def _sf_row_for_path(rows, schema: str, table: str) -> dict | None:
    """The Snowflake registry row a direct ``sf."schema"."table"`` path names.

    Shared by the execution gate (:func:`_sf_guardrail_inputs`) and the
    dependency resolver (:func:`resolve_table_dependencies`), so the two can
    never disagree about which registered table a path reads.
    """
    for r in rows:
        if (r.get("bucket") or "").lower() == schema.lower() and (r.get("source_table") or "").lower() == table.lower():
            return r
    return None


def _kbc_row_matches_path(row: dict, bucket_l: str, table_l: str) -> bool:
    """Whether a Keboola registry row is the table ``kbc."bucket"."table"``
    names (both lowercased). See :func:`_kbc_guardrail_inputs` for why
    ``source_table`` is normalized; the dependency resolver matches through
    this same predicate."""
    from connectors.keboola.storage_api import normalize_source_table

    row_bucket = (row.get("bucket") or "").lower()
    if row_bucket != bucket_l:
        return False
    bare = normalize_source_table(row_bucket, (row.get("source_table") or "").lower())
    return bare == table_l


def _sf_guardrail_inputs(sql: str, sql_lower: str, sys_conn, user, allowed) -> dict | None:
    """Registry + RBAC gate for direct ``sf."schema"."table"`` paths.

    Snowflake is a DuckDB community extension, so ``sf.*`` resolves locally,
    but a qualified path bypasses the master-view RBAC layer. The same
    registration/admin/RBAC rules as BigQuery's ``bq.*`` guard apply here.
    Returns ``None`` when the statement contains no ``sf.*`` path or every path
    is registered and accessible.
    """
    from src.repositories import table_registry_repo

    repo = table_registry_repo()
    is_admin, accessible_set = _direct_path_caller(user, sys_conn, allowed)

    # Comment-masked, for the reason spelled out in `_kbc_guardrail_inputs`:
    # a comment between segments is whitespace to DuckDB but invisible to the
    # shared `qualified_path_re`, so a raw-text scan let `sf/*x*/."S"."T"`
    # through to the ATTACHed catalog ungated.
    matches = list(SF_PATH.finditer(_mask_comments_for_path_scan(sql)))
    rows = repo.list_by_source("snowflake") if matches else []
    for m in matches:
        detail = _sf_path_refusal(
            m.group(1).strip('"'),
            m.group(2).strip('"'),
            rows=rows,
            repo=repo,
            is_admin=is_admin,
            accessible_set=accessible_set,
        )
        if detail is not None:
            return detail
    return None


def _sf_path_refusal(schema_raw: str, table_raw: str, *, rows, repo, is_admin: bool, accessible_set) -> dict | None:
    row = _sf_row_for_path(rows, schema_raw, table_raw)
    if row is None:
        return {
            "reason": "sf_path_not_registered",
            "path": f"sf.{quote_ident(schema_raw)}.{quote_ident(table_raw)}",
            "hint": (
                "Direct Snowflake paths must point to a registered table. "
                "Register via `agnes admin register-table` or use the registered name from `agnes catalog`."
            ),
        }
    policied = _policied_row_over_physical_source(
        repo,
        source_type="snowflake",
        bucket=schema_raw,
        source_table=table_raw,
    )
    if is_admin:
        _note_bypassed_policy([policied])
        return None
    if accessible_set is None or row["id"] not in accessible_set or _ungranted(policied, accessible_set):
        return {
            "reason": "sf_path_access_denied",
            "path": f"sf.{quote_ident(schema_raw)}.{quote_ident(table_raw)}",
        }
    if policied is not None:
        return {
            "reason": "sf_path_policied",
            "path": f"sf.{quote_ident(schema_raw)}.{quote_ident(table_raw)}",
            "registered_as": policied["name"],
            "hint": (
                "This Snowflake table carries an access policy, which is "
                f"enforced under its registered name. Query {policied['name']!r} "
                "instead of the direct sf.* path."
            ),
        }
    return None


def _kbc_guardrail_inputs(sql: str, sql_lower: str, sys_conn, user, allowed) -> dict | None:
    """Registry + RBAC gate for direct ``kbc."bucket"."table"`` paths (#1492).

    The Keboola DuckDB extension resolves locally (like Snowflake's), but the
    ``kbc`` catalog is ATTACHed with the *instance* storage token, so a
    qualified path bypasses the master-view RBAC layer with credentials wider
    than the caller's own grants. The same registration/admin/RBAC rules as
    ``sf.*`` apply. Returns ``None`` when the statement contains no ``kbc.*``
    path or every path is registered and accessible.

    Matching normalizes ``source_table`` through ``normalize_source_table``:
    rows registered by the pre-fix Data-sources wizard stored the full
    ``<bucket>.<table>`` id while the live extension exposes the bare in-bucket
    name (#1189), and a gate that missed those rows would refuse legitimately
    registered tables as unregistered.
    """
    from src.repositories import table_registry_repo

    # Scan comment-masked SQL: DuckDB treats `/* … */` as insignificant
    # whitespace (`SELECT * FROM s/*x*/.orders` parses and runs), but
    # `qualified_path_re` only matches literal whitespace between segments, so
    # a raw-text scan would miss `kbc/*x*/."bucket"."table"` while the ATTACHed
    # catalog served it — the exact read this gate exists to refuse. Masking
    # preserves offsets and never touches quoted identifiers, so the match
    # groups still carry the real bucket/table names. Same reasoning (and the
    # same helper) as `_assert_no_ungranted_catalog_ref`'s layer-(a) scan.
    scan_sql = _mask_comments_for_path_scan(sql)
    if not KBC_PATH.search(scan_sql):
        return None

    repo = table_registry_repo()
    is_admin, accessible_set = _direct_path_caller(user, sys_conn, allowed)
    rows = repo.list_by_source("keboola")

    for m in KBC_PATH.finditer(scan_sql):
        detail = _kbc_path_refusal(
            m.group(1).strip('"'),
            m.group(2).strip('"'),
            rows=rows,
            repo=repo,
            is_admin=is_admin,
            accessible_set=accessible_set,
        )
        if detail is not None:
            return detail
    return None


def _kbc_path_refusal(bucket_raw: str, table_raw: str, *, rows, repo, is_admin: bool, accessible_set) -> dict | None:
    bucket_l, table_l = bucket_raw.lower(), table_raw.lower()
    path = f"kbc.{quote_ident(bucket_raw)}.{quote_ident(table_raw)}"
    row = next((r for r in rows if _kbc_row_matches_path(r, bucket_l, table_l)), None)
    if row is None:
        return {
            "reason": "kbc_path_not_registered",
            "path": path,
            "hint": (
                "Direct Keboola paths must point to a registered table. "
                "Register via `agnes admin register-table` or use the registered name from `agnes catalog`."
            ),
        }
    policied = next(
        (r for r in rows if r.get("access_policy_sql") and _kbc_row_matches_path(r, bucket_l, table_l)),
        None,
    )
    if is_admin:
        _note_bypassed_policy([policied])
        return None
    if accessible_set is None or row["id"] not in accessible_set or _ungranted(policied, accessible_set):
        return {
            "reason": "kbc_path_access_denied",
            "path": path,
        }
    if policied is not None:
        return {
            "reason": "kbc_path_policied",
            "path": path,
            "registered_as": policied["name"],
            "hint": (
                "This Keboola table carries an access policy, which is "
                f"enforced under its registered name. Query {policied['name']!r} "
                "instead of the direct kbc.* path."
            ),
        }
    return None


def _dbx_path_refusal(
    schema: str,
    table: str,
    *,
    rows,
    repo,
    is_admin: bool,
    accessible_set,
    default_catalog: str | None = None,
) -> dict | None:
    from connectors.databricks.remote import (
        PATH_PREFIX,
        _policied_targets,
        _resolve_reference,
        _resolved_targets,
        reference_refusal,
    )

    if default_catalog is None:
        from connectors.databricks.semantic_layer import resolve_databricks_settings

        default_catalog = str((resolve_databricks_settings() or {}).get("catalog") or "")
    remote_rows = [r for r in rows if (r.get("query_mode") or "") == "remote"]
    name, db = table.lower(), schema.lower()
    row, qualified, target_key = _resolve_reference(
        name,
        db,
        PATH_PREFIX,
        {str(r["name"]).lower(): r for r in remote_rows if r.get("name")},
        _resolved_targets(remote_rows, default_catalog),
        default_catalog,
    )
    return reference_refusal(
        f"{PATH_PREFIX}.{schema}.{table}",
        row,
        qualified,
        target_key,
        accessible=accessible_set,
        is_admin=is_admin,
        policied_by_target=_policied_targets(rows, default_catalog),
    )


def _source_path_refusal_for(user, sys_conn, allowed):
    from src.repositories import table_registry_repo
    from src.sql_gate import Refusal
    from src.sql_gate.authorization import _EXTRACT_CATALOG_MESSAGE

    is_admin, accessible_set = _direct_path_caller(user, sys_conn, allowed)
    engines = {
        "sf": ("snowflake", _sf_path_refusal),
        "kbc": ("keboola", _kbc_path_refusal),
        "bq": ("bigquery", _bq_path_refusal),
        "dbx": ("databricks", _dbx_path_refusal),
    }

    def check(catalog: str, schema: str, name: str):
        engine = engines.get(catalog)
        if engine is None:
            if is_admin:
                return None
            return Refusal(
                "sql_reference_not_allowed", 403, _EXTRACT_CATALOG_MESSAGE, subject=f"{catalog}.{schema}.{name}"
            )
        source_type, refusal_fn = engine
        repo = table_registry_repo()
        detail = refusal_fn(
            schema,
            name,
            rows=list(repo.list_by_source(source_type)),
            repo=repo,
            is_admin=is_admin,
            accessible_set=accessible_set,
        )
        if detail is None:
            return None
        message = detail.get("message") or detail.get("hint") or detail["reason"]
        return Refusal(detail["reason"], 403, str(message), subject_detail=detail)

    return check


def _gate_principal(user, sys_conn, allowed):
    from src.sql_gate import GatePrincipal

    registry_rows = table_registry_repo().list_all()
    from src.access_policy import is_admin_bypass

    reads_all = allowed is None
    is_admin = reads_all and is_admin_bypass(user)
    allowed_ids = set(allowed or ())
    readable = frozenset(
        view_name_for_registry_row(r).lower()
        for r in registry_rows
        if r.get("name") and (reads_all or r.get("id") in allowed_ids) and not is_internal_table(r.get("id") or "")
    )

    def internal_readable(name: str) -> bool:
        if isinstance(user, PRINCIPAL_TYPES):
            return True
        try:
            require_table_access(user, name, sys_conn)
        except HTTPException:
            return False
        return True

    principal = GatePrincipal(
        is_admin=is_admin,
        readable_views=readable,
        internal_readable=internal_readable,
        source_path_refusal=_source_path_refusal_for(user, sys_conn, allowed),
        not_in_stack_message=lambda written, name: (
            refuse_table(user, written, surface="query", conn=sys_conn, lookup=name).message
        ),
        not_ready_message=lambda name: _collection_table_not_ready(user, sys_conn, name),
    )
    return principal, registry_rows


@dataclasses.dataclass(frozen=True)
class _BqRouting:
    plan: tuple[str, bool, str | None, str | None]
    error: Exception | None = None
    databricks: bool = False

    @property
    def skips_local_gate(self) -> bool:
        return self.databricks or self.error is not None or (self.plan[1] and self.plan[3] is not None)

    @property
    def pushes_down(self) -> bool:
        return self.plan[1]

    def execution_plan(self) -> tuple[str, bool, str | None, str | None]:
        if self.error is not None:
            raise self.error
        return self.plan


def _routes_to_databricks(sql: str) -> bool:
    from src.remote_engines import referenced_remote_rows, resolve_single_engine

    try:
        return resolve_single_engine(referenced_remote_rows(sql, sql.strip().lower())) == "databricks"
    except Exception:  # noqa: BLE001
        return False


def _plan_bq_routing(sql: str, conn) -> _BqRouting:
    normalized = _strip_trailing_semicolon_outside_comments(sql)
    databricks = _routes_to_databricks(normalized)
    try:
        return _BqRouting(_bq_remote_execution_plan(normalized, conn), databricks=databricks)
    except Exception as exc:  # noqa: BLE001
        return _BqRouting((sql, False, None, None), exc, databricks=databricks)


def _sql_gate_verdict(sql: str, *, analytics, user, sys_conn, allowed, view=None, input_names=frozenset()):
    from connectors.internal.access import internal_table_ids
    from src.db import CatalogSnapshotUnavailable
    from src.sql_gate import (
        CatalogView,
        Refusal,
        catalog_unavailable_refusal,
        check_sql,
        refusal_to_http,
    )

    principal, registry_rows = _gate_principal(user, sys_conn, allowed)
    if view is None:
        extra = [view_name_for_registry_row(r) for r in registry_rows if r.get("name") or r.get("id")]
        try:
            view = CatalogView.from_connection(
                analytics, extra_default_names=[*extra, *internal_table_ids()], input_names=input_names
            )
        except CatalogSnapshotUnavailable:
            return refusal_to_http(catalog_unavailable_refusal())
    result = check_sql(sql, view=view, principal=principal)
    if isinstance(result, Refusal):
        return refusal_to_http(result)
    return result


@dataclasses.dataclass(frozen=True)
class _LocalGate:
    verdict: object
    skipped: bool = False

    def enforce(self):
        if isinstance(self.verdict, HTTPException):
            raise self.verdict
        return self.verdict

    def reference_test(self, sql_lower: str):
        if isinstance(self.verdict, HTTPException) and self.skipped:
            return _bigquery_name_reading(sql_lower)
        return _relation_names_test(self.enforce())


def _internal_only_sql_gate(sql: str, *, user, sys_conn, allowed) -> _LocalGate:
    from connectors.internal.access import internal_table_ids
    from src.sql_gate import CatalogView

    view = CatalogView.of_default_names(internal_table_ids())
    gate = _LocalGate(_sql_gate_verdict(sql, analytics=None, user=user, sys_conn=sys_conn, allowed=allowed, view=view))
    gate.enforce()
    return gate


def _run_sql_gate(
    sql: str, *, analytics, user, sys_conn, allowed, routing: _BqRouting, input_names: frozenset[str] = frozenset()
) -> _LocalGate:
    gate = _LocalGate(
        _sql_gate_verdict(
            sql, analytics=analytics, user=user, sys_conn=sys_conn, allowed=allowed, input_names=input_names
        ),
        skipped=routing.skips_local_gate,
    )
    if not routing.skips_local_gate:
        gate.enforce()
    return gate


def _databricks_attach_views_available(sql_lower: str, rows: list[dict] | None = None) -> bool:
    """True when DuckDB can resolve this statement's Databricks tables itself.

    That is only the case on an instance where the operator opted into the
    experimental Unity Catalog ATTACH: the orchestrator then holds a master
    view per ``query_mode='remote'`` Databricks row and the ordinary local
    execution path can join it against local parquets. Asking the catalog is
    the honest test — the config flag says what was *intended*, the view says
    what actually got built (the extension may have failed to install, the
    ATTACH may have been refused by the host allowlist).

    ``rows`` is the registry the caller already holds (the dependency
    resolver's injected catalog); ``None`` reads the live registry.
    """
    try:
        from src.repositories import table_registry_repo

        source = (
            table_registry_repo().list_by_source("databricks")
            if rows is None
            else [r for r in rows if (r.get("source_type") or "") == "databricks"]
        )
        rows = [r for r in source if (r.get("query_mode") or "") == "remote" and r.get("name")]
        references = NameReferences(mask_backticks(sql_lower))
        referenced = [str(r["name"]) for r in rows if str(r["name"]).lower() in references]
        if not referenced:
            return False
        analytics = get_analytics_db_readonly()
        try:
            views = {name.lower() for name in local_view_names(analytics)}
        finally:
            analytics.close()
        return all(n.lower() in views for n in referenced)
    except Exception:
        # No catalog, no ATTACH — the caller's refusal branch is the safe answer.
        logger.debug("databricks attach-view probe failed; treating as unavailable", exc_info=True)
        return False


def _databricks_remote_plan(sql: str, sql_lower: str, sys_conn, user, allowed):
    """Decide whether this statement runs on a Databricks warehouse, and how.

    Returns a plan dict (``{"sql": <warehouse-native SQL>, "settings": …}``) or
    ``None`` when no Databricks remote row is referenced — in which case the
    caller proceeds down the unchanged BigQuery / local path.

    Raises ``HTTPException`` for the three refusals an analyst can trigger:
    mixing two remote engines in one statement (400), naming an unregistered or
    un-granted Databricks table (403), and Databricks not being configured on
    this instance at all (503).
    """
    from src.remote_engines import (
        CrossEngineError,
        referenced_remote_rows,
        references_non_engine_tables,
        resolve_single_engine,
    )

    try:
        engine = resolve_single_engine(referenced_remote_rows(sql, sql_lower))
    except CrossEngineError as exc:
        raise HTTPException(status_code=400, detail=exc.detail()) from exc
    if engine != "databricks":
        return None

    # Cross-source bail. The whole statement ships to the warehouse, so a
    # reference to anything the warehouse cannot see — a local parquet, a
    # materialized one, a Jira table — would resolve against nothing there.
    # BigQuery answers this by falling back to DuckDB's ATTACH-catalog path;
    # Databricks has no such fallback unless the operator opted into the
    # experimental Unity Catalog ATTACH (see `docs/DATA_SOURCES.md`), in which
    # case DuckDB already holds a view for the row and returning None here
    # lets the local path do the join. Otherwise: refuse, and name the tables.
    foreign = references_non_engine_tables(sql_lower, "databricks")
    if foreign:
        if _databricks_attach_views_available(sql_lower):
            return None
        raise HTTPException(
            status_code=400,
            detail={
                "reason": "remote_cross_source_unsupported",
                "engine": "databricks",
                "tables": foreign,
                "message": (
                    "This query joins a remote Databricks table with data that only exists "
                    f"on this server ({', '.join(foreign)}). The statement runs entirely on "
                    "the warehouse, which cannot see it."
                ),
                "hint": (
                    "Register the Databricks side as a query_mode='materialized' table so it "
                    "syncs to a parquet, then join locally with `agnes query`."
                ),
            },
        )

    from connectors.databricks.remote import DatabricksRemoteError, guardrail_inputs, rewrite_to_native
    from connectors.databricks.semantic_layer import resolve_databricks_settings

    settings = resolve_databricks_settings()
    if settings is None:
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "databricks_not_configured",
                "message": (
                    "This query references a Databricks table but the instance has no Databricks connection configured."
                ),
                "hint": (
                    "Set data_source.databricks.host + warehouse_id (instance.yaml or "
                    "/admin/server-config) and the DATABRICKS_TOKEN env var / vault secret."
                ),
            },
        )

    default_catalog = str(settings.get("catalog") or "")
    dbx_admin, dbx_accessible = _direct_path_caller(user, sys_conn, allowed)
    dbx_allowed = list(dbx_accessible) if dbx_accessible is not None else None
    try:
        name_lookups, blocked = guardrail_inputs(
            sql,
            sql_lower,
            allowed=dbx_allowed,
            is_admin=dbx_admin,
            default_catalog=default_catalog,
        )
        if blocked is not None:
            # "I can't parse this" is a bad request; everything else the gate
            # returns is an authorization answer.
            status = 400 if blocked.get("reason") == "databricks_sql_unparseable" else 403
            raise HTTPException(status_code=status, detail=blocked)
        native_sql = rewrite_to_native(sql, name_lookups, default_catalog)
    except DatabricksRemoteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc

    return {
        "sql": native_sql,
        "settings": settings,
        "tables": [n for n, _c, _s, _t in name_lookups],
        "name_lookups": name_lookups,
        "default_catalog": default_catalog,
        "parameters": [],
    }


class UnresolvedTableDependency(Exception):
    """A statement names a table the registry cannot account for.

    Raised by :func:`resolve_table_dependencies`; every caller must treat it
    as "not allowed" — a dependency nobody can name is one nobody can
    re-check.
    """

    def __init__(self, reference: str) -> None:
        self.reference = reference
        super().__init__(f"could not resolve table reference {reference!r}")


#: Remote-extension pseudo-catalogs; each has a path pass of its own below.
_PATH_PREFIXES = frozenset({"bq", "sf", "kbc", "dbx"})

#: Schemas an unqualified-catalog reference may carry without naming a data
#: source: the default schema of the master views, and catalog metadata.
_PLAIN_SCHEMAS = frozenset({"", "main", "information_schema", "pg_catalog"})

#: A three-part dotted identifier, for when DuckDB will not parse a statement
#: (a backtick BQ path, say). Run over a copy with literals, comments and
#: backtick segments masked.
_THREE_PART_PATH = re.compile(
    r'(?<![\w."])("[^"]+"|[a-z_][\w$]*)\s*\.\s*("[^"]+"|[a-z_][\w$]*)\s*\.\s*("[^"]+"|[a-z_][\w$]*)',
    re.IGNORECASE,
)


def _dependency_reading(text: str, text_lower: str):
    from src.sql_gate import Refusal, parse_sql
    from src.sql_length import max_inspected_sql_bytes

    parsed = parse_sql(text, max_bytes=max_inspected_sql_bytes())
    if isinstance(parsed, Refusal):
        return _bigquery_name_reading(text_lower), None
    return _relation_names_test(parsed), [(r.catalog, r.schema, r.name) for r in parsed.relations]


def resolve_table_dependencies(
    sql: str,
    *,
    catalog=None,
    require_resolved: bool = False,
    require_registered: bool = False,
    skip_names: Iterable[str] = (),
) -> list[str]:
    """Registry ids of every table ``sql`` reads, resolved the way execution
    resolves them — or :class:`UnresolvedTableDependency`.

    The execution path (:func:`run_catalog_query`) never produces a list of
    the tables it read; it gates each spelling a table can take on its own
    pass. This walks the same spellings with the same matchers, minus the
    grant decision, so a caller that must re-check access LATER (the
    artifacts viewer cache, which serves rows the query produced earlier)
    re-checks the tables execution actually resolved:

    - a bare registry id or display name;
    - an internal table (``find_internal_refs``);
    - ``bq."dataset"."table"`` and a full backtick path (``find_by_bq_path``,
      the BigQuery gate's lookup);
    - ``sf.*`` / ``kbc.*`` (the Snowflake / Keboola gates' matchers);
    - a Databricks statement (the Databricks gate's own reference resolution,
      which also covers warehouse-native qualified names).

    Anything else qualified — a local extract catalog, an unregistered or
    unmatched path, an unknown schema — raises: a reference this function
    cannot map to a registry row is one whose access nobody can re-check, so
    it must not be treated as "no dependencies". A statement DuckDB will not
    parse falls back to a text scan that is conservative in the same
    direction.

    ``catalog`` is the table registry (defaults to ``table_registry_repo()``);
    injected so a caller that already holds one resolves against it.
    """
    from src.remote_engines import referenced_remote_rows_among, references_non_engine_tables_among

    repo = catalog if catalog is not None else table_registry_repo()
    text = _strip_trailing_semicolon_outside_comments(sql.strip())
    text_lower = text.lower()
    rows = list(repo.list_all())
    ids: list[str] = []

    def add(row_id) -> None:
        if row_id and str(row_id) not in ids:
            ids.append(str(row_id))

    for rid in find_internal_refs(text):
        add(rid)

    references, qualified = _dependency_reading(text, text_lower)
    skipped = {n.lower() for n in skip_names}
    for r in rows:
        rid = str(r.get("id") or "")
        name = str(r.get("name") or "")
        if rid and (
            (rid.lower() not in skipped and references(rid.lower()))
            or (name and name.lower() not in skipped and references(name.lower()))
        ):
            add(rid)
    remote_rows = [{**r, "name": None} if str(r.get("name") or "").lower() in skipped else r for r in rows]

    path_scan = _mask_comments_for_path_scan(text)
    for m in BQ_PATH.finditer(path_scan):
        bucket, table = m.group(1).strip('"'), m.group(2).strip('"')
        row = repo.find_by_bq_path(bucket, table)
        if row is None:
            raise UnresolvedTableDependency(f"bq.{bucket}.{table}")
        add(row.get("id"))
    for m in _BACKTICK_FULL_PATH.finditer(text):
        ds, table = m.group(2), m.group(3)
        row = repo.find_by_bq_path(ds, table)
        if row is None:
            raise UnresolvedTableDependency(f"{m.group(1)}.{ds}.{table}")
        add(row.get("id"))
    sf_rows = [r for r in rows if (r.get("source_type") or "") == "snowflake"]
    for m in SF_PATH.finditer(path_scan):
        schema, table = m.group(1).strip('"'), m.group(2).strip('"')
        row = _sf_row_for_path(sf_rows, schema, table)
        if row is None:
            raise UnresolvedTableDependency(f"sf.{schema}.{table}")
        add(row.get("id"))
    kbc_rows = [r for r in rows if (r.get("source_type") or "") == "keboola"]
    for m in KBC_PATH.finditer(path_scan):
        bucket, table = m.group(1).strip('"'), m.group(2).strip('"')
        row = next((r for r in kbc_rows if _kbc_row_matches_path(r, bucket.lower(), table.lower())), None)
        if row is None:
            raise UnresolvedTableDependency(f"kbc.{bucket}.{table}")
        add(row.get("id"))

    # Mirror `_databricks_remote_plan`'s route choice exactly. A Databricks
    # statement that also names a table the warehouse cannot see runs on
    # local DuckDB when the Unity Catalog ATTACH built a master view for every
    # Databricks row it names; then it resolves like any local statement (the
    # registry-name pass above already holds both sides' ids, and the
    # qualified-reference check below still fails closed on anything else).
    # Without those views execution refuses it, and the Databricks-only
    # resolution below raises for the foreign table -- the same answer.
    databricks_on_warehouse = "databricks" in referenced_remote_rows_among(text, text_lower, remote_rows)
    if databricks_on_warehouse and references_non_engine_tables_among(text_lower, "databricks", remote_rows):
        databricks_on_warehouse = not _databricks_attach_views_available(text_lower, remote_rows)
    if databricks_on_warehouse:
        # The statement ships to the warehouse whole, and the Databricks gate
        # refuses every reference it cannot map -- warehouse-native qualified
        # names included -- so its resolution is complete on its own.
        from connectors.databricks.remote import referenced_row_ids
        from connectors.databricks.semantic_layer import resolve_databricks_settings

        settings = resolve_databricks_settings() or {}
        dbx_rows = [
            r
            for r in remote_rows
            if (r.get("source_type") or "") == "databricks" and (r.get("query_mode") or "") == "remote"
        ]
        dbx_ids = referenced_row_ids(text, dbx_rows, str(settings.get("catalog") or ""))
        if dbx_ids is None:
            raise UnresolvedTableDependency("databricks statement")
        for rid in dbx_ids:
            add(rid)
        return ids

    if qualified is not None:
        for cat, schema, table in qualified:
            if cat in _PATH_PREFIXES:
                continue  # resolved by its path pass above
            if cat or schema not in _PLAIN_SCHEMAS:
                raise UnresolvedTableDependency(".".join(p for p in (cat, schema, table) if p))
            if require_resolved and schema != "information_schema" and schema != "pg_catalog":
                known = {i.lower() for i in ids}
                known |= {str(r.get("name") or "").lower() for r in rows if str(r.get("id") or "") in ids}
                if table.lower() not in known:
                    raise UnresolvedTableDependency(table)
            elif require_registered and schema not in ("information_schema", "pg_catalog"):
                if table.lower() not in _registered_names(ids, rows) | skipped:
                    raise UnresolvedTableDependency(table)
    else:
        masked = mask_backticks(_mask_sql_for_guard(text_lower, mask_comments=True))
        for m in _THREE_PART_PATH.finditer(masked):
            if m.group(1).strip('"') not in _PATH_PREFIXES:
                raise UnresolvedTableDependency(m.group(0))
        if require_resolved:
            _require_bigquery_relations_resolved(text, ids, repo)
        elif require_registered:
            _require_bare_names_registered(text, _registered_names(ids, rows) | skipped)
    return ids


def _registered_names(ids: list[str], rows: list[dict]) -> set[str]:
    matched = [r for r in rows if str(r.get("id") or "") in ids]
    return {str(r.get("id") or "").lower() for r in matched} | {str(r.get("name") or "").lower() for r in matched}


def _require_bare_names_registered(text: str, known: set[str]) -> None:
    import sqlglot
    from sqlglot import exp
    from sqlglot.optimizer.scope import traverse_scope

    def unresolved(scope) -> str | None:
        visible = {name.lower() for name in scope.cte_sources}
        for table in scope.tables:
            if not isinstance(table.this, exp.Identifier) or not table.name or table.db or table.catalog:
                continue
            name = table.name.lower()
            if name not in visible and name not in known and name not in _recursive_cte_names(table):
                return str(table.name)
        return None

    try:
        statements = [t for t in sqlglot.parse(text, read="bigquery") if t is not None]
        scopes = [scope for statement in statements for scope in traverse_scope(statement)]
        missing = next((name for name in map(unresolved, scopes) if name is not None), None)
    except Exception:  # noqa: BLE001
        return
    if missing is not None:
        raise UnresolvedTableDependency(missing)


def _recursive_cte_names(node) -> set[str]:
    from sqlglot import exp

    names: set[str] = set()
    with_node = node.find_ancestor(exp.With)
    while with_node is not None:
        if with_node.args.get("recursive"):
            names |= {cte.alias_or_name.lower() for cte in with_node.expressions}
        with_node = with_node.find_ancestor(exp.With)
    return names


def _require_bigquery_relations_resolved(text: str, ids: list[str], repo) -> None:
    import sqlglot
    from sqlglot import exp

    rule = "For BigQuery tables in a workflow, write full dataset paths; use UNNEST for arrays; CTEs are not supported"
    try:
        statements = [t for t in sqlglot.parse(text, read="bigquery") if t is not None]
    except sqlglot.errors.SqlglotError:
        raise UnresolvedTableDependency(f"query cannot be verified. {rule}") from None
    if len(statements) != 1 or statements[0].find(exp.CTE) is not None:
        raise UnresolvedTableDependency(f"query cannot be verified. {rule}")
    for table in statements[0].find_all(exp.Table):
        if not table.name or not (table.db or table.catalog):
            raise UnresolvedTableDependency(f"{table.name or 'a table'} is not a full dataset path. {rule}")
        row = repo.find_by_bq_path(table.db or table.catalog, table.name)
        if row is None:
            raise UnresolvedTableDependency(f"{table.sql(dialect='bigquery')} is not a registered table. {rule}")
        if str(row.get("id")) not in ids:
            ids.append(str(row.get("id")))


class _PolicyResolutionFailed(Exception):
    """A policy resolver failed for a reason that is NOT "unregistered name".

    Deliberately not a ``PolicyError`` subclass, and belt-and-braces since
    #1979: ``rewrite_sql``'s resolution loop now swallows only
    ``PolicyUnknownTable`` (the registry's "no such table" signal, and what
    keeps every query naming a CTE or an ``information_schema`` view
    working), so a plain ``PolicyError`` from ``policied_relation`` already
    propagates on its own. What is still ONLY expressible with this type is a
    failure raised by the engine-specific wrapping these resolvers do AROUND
    ``policied_relation`` — a Databricks parameter-binding or native-rewrite
    error — which has no ``PolicyUnknownTable``/``PolicyError`` split of its
    own and, raised as the base type, would land in the swallowed arm of any
    future ``except`` that widens again. Being swallowed there makes a
    policied table look unpolicied, i.e. serves it unfiltered.
    """

    def __init__(self, table_id: str) -> None:
        self.table_id = table_id
        super().__init__(f"policy resolution failed for {table_id!r}")


def _table_is_registered(name_or_id: str) -> bool:
    """Does the registry know this name? Distinguishes an unknown name (a CTE,
    an ``information_schema`` view — must stay swallowed) from a genuine
    resolution failure on a table that does exist.

    ``policied_relation`` now answers that itself (``PolicyUnknownTable`` vs.
    ``PolicyError``, #1979); this stays as the resolvers' own second opinion,
    because they wrap that call in engine-specific work whose failures are not
    typed that way.

    Resolves through the SAME ``find_registry_row`` the policy resolver uses,
    so the two can never disagree about whether a name is registered — an
    exact-equality lookup here would have called an upper-cased reference to
    a policied table "unknown" and let its resolution failure stay swallowed
    (#1979, security review). Ambiguous case-variant rows ARE registered, and
    fail closed downstream."""
    try:
        return find_registry_row(name_or_id) is not None
    except PolicyError:
        return True


def _assert_policy_substitution_complete(expected_ids, actual_ids) -> None:
    """Every table the first policy pass flagged must still be policied after
    the engine-specific second pass (§17 — every failure denies).

    Both remote arms run ``rewrite_sql`` twice: once with the default DuckDB
    resolver to decide whether a policy is in play at all, then again with an
    engine resolver that transpiles and binds. Only the second can fail on
    engine-specific work, and its failure mode used to be silent:
    ``rewrite_sql`` swallowed every ``PolicyError`` from ``resolve``, so the
    table dropped out of ``policied_table_ids``, the substitution never
    happened, and what executed was the caller's own unfiltered statement —
    returned with a 200. That hole is closed at the source now (#1979: only
    ``PolicyUnknownTable`` is swallowed).

    That is the worst shape a policy bug can take, so it keeps a positive
    invariant rather than trusting the failure paths — including any future
    resolver that loses a table without raising at all: compare the two passes
    and deny on any table the second one lost.
    """
    actual = set(actual_ids or [])
    missing = [t for t in (expected_ids or []) if t not in actual]
    if missing:
        raise PolicyError(missing[0])


def _assert_databricks_policy_columns_unique(plan: dict, columns) -> None:
    """Fail closed when a POLICIED Databricks read produced duplicate column names.

    §17's masking rule: a policy written ``SELECT * EXCEPT (national_id),
    md5(email) AS email`` leaves ``email`` out of the EXCEPT list, so the star
    still emits the plaintext column and the re-derived one appends a second
    with the same name. Whoever reads ``row["email"]`` may get the plaintext.

    Each engine closes this differently, and Databricks is the one that closes
    it nowhere by default. DuckDB reads get ``assert_policied_reads_unique``,
    which DESCRIBEs the policy body up front. BigQuery needs no guard at all —
    its jobs API rejects a result with duplicate column names, so a leaky
    policy simply fails. Spark/Databricks permits duplicates, and the save-time
    probe cannot cover a `query_mode='remote'` row either: with no local master
    view, `probe_policy` takes its "nothing to check yet" early return.

    So the check happens on the columns the warehouse actually returned. That
    is after execution — the rows are already in this process — but nothing
    reaches the caller, which is what fail-closed means here. Checking earlier
    would cost a `LIMIT 0` probe round-trip on every policied query to defend
    against a policy shape the save-time validator already rejects everywhere
    it can see the schema.
    """
    policied = plan.get("policied_table_ids") or []
    if not policied:
        return
    assert_unique_output_columns(list(columns or []), policied[0])


def _policy_parse_dialect(sql: str, sql_lower: str) -> str:
    """Which SQL dialect the policy machinery should parse this statement in.

    `rewrite_sql`'s FIRST call decides whether a policied table is touched at
    all, and it happens before any engine planning — so without this it parsed
    every statement as DuckDB. On a Databricks statement that is not a
    cosmetic mismatch: sqlglot's DuckDB parser rejects backtick-quoted
    identifiers outright, so `SELECT * FROM \\`main\\`.\\`sales\\`.\\`orders\\`` — the
    shape you get by copying a query out of the Databricks UI, which this
    connector explicitly supports — fails to parse, and
    `_scan_unparseable_for_policied_table` then denies the whole query with
    `policy_error` the moment it mentions a policied table. `MEASURE()` is the
    same story. That is exactly the deny this feature set out to remove.

    Engine detection is a registry + text scan (`referenced_remote_rows` masks
    backticks and matches names), never a parse, so it is safe to run this
    early. A cross-engine statement resolves to no single engine here; the
    planner reports that properly a few lines later, so this just falls back
    to the historical default rather than raising twice.

    Mentioning a Databricks table is NOT sufficient. With the experimental
    Unity Catalog ATTACH on, a statement that also references local data is
    planned as an ordinary DuckDB query (the planner declines, and DuckDB has a
    view for the remote row) — rendering the caller's SQL through sqlglot's
    Databricks generator and then executing it on DuckDB would change its
    meaning, and DuckDB-only syntax such as ``SELECT * EXCLUDE (col)`` would
    fail the Databricks parse and deny. So the answer is "databricks" only for
    a statement that will actually run on the warehouse: single-engine, and
    naming nothing the warehouse cannot see.
    """
    from src.remote_engines import (
        CrossEngineError,
        referenced_remote_rows,
        references_non_engine_tables,
        resolve_single_engine,
    )

    try:
        engine = resolve_single_engine(referenced_remote_rows(sql, sql_lower))
    except CrossEngineError:
        return "duckdb"
    if engine != "databricks":
        return "duckdb"
    if references_non_engine_tables(sql_lower, "databricks"):
        # Either the planner refuses this outright (ATTACH off) or it falls
        # through to local execution (ATTACH on). Neither runs on the
        # warehouse, so neither wants the warehouse's dialect.
        return "duckdb"
    return "databricks"


def _databricks_policy_resolver(*, default_catalog: str):
    """A ``rewrite_sql`` ``resolve`` callable that returns Databricks-dialect
    policy bodies, native-path-rewritten, with the array-valued variable
    already expanded into scalar markers.

    Doing the expansion HERE, per policy body, rather than over the finished
    statement is deliberate. ``bind_policy_parameters`` has to parse and
    re-render whatever it is handed; handing it the whole caller statement
    would round-trip the analyst's SQL through sqlglot a second time for no
    reason. A policy body is small, admin-authored and already validated, and
    the BigQuery arm likewise round-trips only the body (via its transpile).

    The returned relation's ``params`` are the *generated scalar* parameters,
    so ``rewrite_sql``'s own param merge produces a flat ``name -> value`` dict
    with no list left in it — which is precisely what the Statement Execution
    API can bind.
    """
    from connectors.databricks.policy_params import (
        DatabricksPolicyBindingError,
        bind_policy_parameters,
    )
    from connectors.databricks.remote import DatabricksPolicyRewriteError, policy_body_to_native

    def resolve(table_id: str, principal):
        try:
            relation = policied_relation(table_id, principal, dialect="databricks")
        except PolicyError as exc:
            # "No such registered table" must stay swallowed (or every CTE
            # name breaks); a genuine resolution failure — a Databricks
            # transpile error, a policy body that no longer parses — must not.
            # `policied_relation` distinguishes the two by type since #1979,
            # so this is now a second opinion rather than the only one: only
            # the second kind can happen after the DuckDB pass already
            # resolved this name successfully, so re-raise it as the type no
            # `except PolicyError` anywhere can absorb.
            if _table_is_registered(table_id):
                raise _PolicyResolutionFailed(exc.table_id) from exc
            raise
        if not relation.policied:
            return relation
        try:
            body_sql, parameters = bind_policy_parameters(relation.relation_sql, relation.params)
        except DatabricksPolicyBindingError as exc:
            # NOT PolicyError: this is engine-side work AROUND the resolver,
            # so it carries no unknown-vs-refused type split of its own — the
            # non-swallowable type is what keeps a binding failure from
            # dropping the policy and executing the caller's unfiltered
            # statement.
            raise _PolicyResolutionFailed(relation.table_id) from exc
        try:
            native_body = policy_body_to_native(relation.table_id, body_sql, default_catalog)
        except DatabricksPolicyRewriteError as exc:
            # Same reasoning as the binding failure above: anything other than
            # the non-swallowed type would execute the caller's SQL unfiltered.
            raise _PolicyResolutionFailed(relation.table_id) from exc
        return dataclasses.replace(
            relation,
            relation_sql=native_body,
            # The WHOLE API entry is the value, not just its ``value`` field.
            # `bind_policy_parameters` omits ``value`` entirely for a NULL bind
            # (that is how the Statement Execution API binds SQL NULL, and it
            # is the fail-closed choice), so flattening to ``{name: value}``
            # both raised ``KeyError`` on such an entry and, had it used
            # ``.get()``, would have re-emitted it as JSON ``null`` instead of
            # omitting the field — losing the NULL-vs-empty-string distinction
            # the binding module exists to preserve. `rewrite_sql` only
            # ``update()``s this dict, so the value type is its own business.
            params={p["name"]: p for p in parameters},
        )

    return resolve


def _apply_databricks_policies(plan: dict, sql: str, principal, *, expected_ids=None) -> list[str]:
    """Rewrite ``plan`` in place so a policied table is read through its
    policy, and return the policied registry ids.

    Like the BigQuery arm (§7.3) the policy substitution runs over the
    caller's own BARE table names — a prior name-to-native pass would leave the
    AST rewrite nothing to match, since it turns the caller's reference into a
    backtick path sqlglot no longer recognises as the same table.
    """
    from connectors.databricks.remote import (
        DatabricksPolicyRewriteError,
        DatabricksRemoteError,
        rewrite_table_references_to_native,
    )

    default_catalog = plan["default_catalog"]
    name_lookups = plan["name_lookups"]

    try:
        resolve = _databricks_policy_resolver(default_catalog=default_catalog)
        spliced_sql, policy_params, policied_table_ids = rewrite_sql(
            sql,
            principal,
            resolve=resolve,
            dialect="databricks",
        )
        # Deny if the engine pass lost a table the DuckDB pass had flagged —
        # the silent-drop shape `_assert_policy_substitution_complete` exists
        # for. Checked BEFORE the early return, because that return is exactly
        # what would leave `plan["sql"]` unfiltered.
        _assert_policy_substitution_complete(expected_ids, policied_table_ids)
        if not policied_table_ids:
            return []

        policied_names = set()
        for tid in policied_table_ids:
            name = str((table_registry_repo().get(tid) or {}).get("name") or "").strip()
            if not name:
                # The id came out of `rewrite_sql`, which resolved it against
                # this same registry, so an unresolvable name here means the
                # row moved underneath us. Deny: the alternative is an empty
                # exclusion set, which silently reintroduces the alias-rewrite
                # bug this exclusion exists to prevent.
                raise PolicyError(tid)
            policied_names.add(name.lower())

        outer_lookups = [entry for entry in name_lookups if entry[0].lower() not in policied_names]
        try:
            native_sql = rewrite_table_references_to_native(spliced_sql, outer_lookups, default_catalog)
        except DatabricksPolicyRewriteError as exc:
            logger.warning(
                "databricks policied statement for %s could not be rewritten to native paths: %s",
                policied_table_ids[0],
                exc,
            )
            raise PolicyError(policied_table_ids[0]) from exc
    except _PolicyResolutionFailed as exc:
        raise PolicyError(exc.table_id) from exc
    except DatabricksRemoteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc

    plan["sql"] = native_sql
    # The entries are already in the API's shape (see `_databricks_policy_resolver`);
    # rebuilding them from name+value would drop the omitted-`value` NULL form.
    plan["parameters"] = list(policy_params.values())
    plan["policied_table_ids"] = list(policied_table_ids)
    return policied_table_ids


def _execute_databricks_plan(plan: dict, limit: int, user_id: str, *, timeout_s: float | None = None):
    """Run a planned Databricks statement; return ``(columns, rows, truncated, bytes)``.

    Holds the caller's concurrent-scan slot for the duration. That slot is the
    one piece of the quota machinery that transfers cleanly across engines —
    it limits how many expensive external queries one user can have in flight,
    which is exactly as true of a SQL warehouse as of BigQuery.

    The *daily byte budget* deliberately does NOT apply: it is denominated in
    BigQuery scanned bytes, and Databricks reports returned bytes on a
    different engine with different pricing. Charging one against the other
    would either block a Databricks query because of BigQuery spend or quietly
    inflate the BigQuery budget with numbers that do not mean the same thing.
    Databricks cost is bounded by ``max_bytes_per_remote_query`` +
    ``remote_query_timeout_seconds`` instead.

    When the statement touches a policied table, ``_apply_databricks_policies``
    has already rewritten ``plan["sql"]`` to read through the policy body and
    filled ``plan["parameters"]`` with the identity values it binds. Those
    travel as Statement Execution API request parameters, never as spliced SQL
    text — the same guarantee the DuckDB and BigQuery arms give (§6.2).

    ``timeout_s`` is a caller's deadline (the artifacts refresh): it can only
    shorten the configured ``remote_query_timeout_seconds``, never extend it,
    and the client cancels the statement on the warehouse when it expires.
    ``None`` leaves the configured value alone.
    """
    from connectors.databricks.remote import DatabricksRemoteError, execute_select

    statement_timeout_s = _databricks_statement_timeout_s()
    if timeout_s:
        statement_timeout_s = min(statement_timeout_s, float(timeout_s))
    quota = _build_quota_tracker()
    try:
        with quota.acquire(user=user_id):
            result = execute_select(
                plan["sql"],
                settings=plan["settings"],
                limit=limit,
                cap_bytes=_databricks_remote_cap_bytes(),
                timeout_s=statement_timeout_s,
                parameters=plan.get("parameters") or None,
            )
            _assert_databricks_policy_columns_unique(plan, result[0])
            return result
    except PolicyError as exc:
        # §16: a policy failure names the table and nothing else — never the
        # engine's own message, which can quote literals out of the policy body.
        raise HTTPException(status_code=500, detail={"reason": "policy_error", "table": exc.table_id}) from exc
    except QuotaExceededError as exc:
        raise HTTPException(
            status_code=429,
            detail={
                "reason": "concurrent_scans_exceeded",
                "kind": exc.kind,
                "current": exc.current,
                "limit": exc.limit,
                "retry_after_seconds": exc.retry_after_seconds,
            },
        ) from exc
    except DatabricksRemoteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc


# `_assert_no_policied_remote_engine` lived here and refused any policied read
# bound for Databricks, because only BigQuery had a path that carried the
# policy across the engine boundary. Databricks has one now
# (`_apply_databricks_policies`), so both registered remote engines enforce
# rather than refuse and the helper had no caller left. A future engine does
# not get to inherit a generic refusal: it has to answer the same question
# these two did — how does the policy travel, and how do its values bind
# without being spliced into SQL text.


# The reserved-keyword set and the table-reference-position regex moved to
# `src/remote_engines.py` when Databricks gained a rewriter of its own — both
# engines must agree on which bare names are safe to substitute where, and a
# second copy would have drifted the first time one engine's keyword list grew.
_SQL_RESERVED_NAMES = SQL_RESERVED_NAMES
_TABLE_REF_PREFIX_RE = TABLE_REF_PREFIX_RE


def _rewrite_bq_table_refs_to_native(
    sql: str,
    name_lookups: list,
    project: str,
) -> str:
    """Core identifier rewrite: DuckDB-flavor table references → BQ-native
    backtick form. Shared between dry-run and execution-path rewriters.

    Two transformations:

    1. Each registered remote-BQ name (word-boundary, case-insensitive)
       → ``\\`<project>.<bucket>.<source_table>\\````. A SINGLE re.sub call
       with an alternation regex sorted longest-first replaces every
       occurrence in one pass — important to avoid cross-contamination
       (Devin Review on query.py:464). The previous iterative approach
       (one re.sub per name, longest-first) corrupted output when the
       project ID contained a registered table name as a hyphen-delimited
       word: Pass 1 iter N's `\\bname\\b` regex would match INSIDE the
       backticked replacement text from a prior iter. Concrete repro:
       project = `my-ue-project`, registered names `orders` + `ue`, SQL
       `FROM orders JOIN ue` → after iter 1 (orders): the backticked path
       contains `my-ue-project`, then iter 2 (ue) matches the `ue` inside
       it. Single-pass alternation processes each source position exactly
       once, so the freshly-inserted backticked text isn't re-scanned.

    2. ``bq."<ds>"."<tbl>"`` (and the unquoted variant) → ``\\`<project>.<ds>.<tbl>\\````.
       Distinct pattern from Pass 1, no overlap, separate re.sub.

    The rewrite is regex-only (no SQL parser), but string literals and
    comments are handled LEXICALLY: `rewrite_bare_names`
    (`src/remote_engines.py`) matches Pass 1 against a copy of the SQL masked
    by BigQuery's own lexical rules (`src.sql_masking.mask_engine_sql` —
    backslash escapes, triple-quoted and `r`/`b`-prefixed literals, `"…"` as a
    string, `--` / `#` / `/* */` comments) and splices replacements into the
    ORIGINAL text by span. A registered name that is only a string's VALUE
    (`SELECT 'unit_economics' AS tag`) or sits in a comment is therefore never
    mistaken for a table reference.

    CTE shadowing: a `WITH unit_economics AS (...)` followed by `FROM
    unit_economics` would also rewrite the `FROM` reference. BQ then treats
    the CTE as unreferenced (legal) and the rewriter's caller deals with
    the consequence — over-estimation for dry-run, fall-through-to-ATTACH
    via BQ parse error for execution.

    Syntactic role: a match is substituted only where sqlglot, parsing the
    statement in the engine dialect, puts an unqualified table name or the
    table half of a ``name.column`` reference — so ``SELECT id, CASE WHEN``
    with a registered table named ``case``, or ``SELECT revenue FROM
    revenue``, keeps its keyword / column. sqlglot hands back source offsets,
    which is what DuckDB's ``json_serialize_sql`` (a set of names only) could
    not. When the statement does not parse in that dialect the regex's
    position rules remain the fallback (see ``rewrite_bare_names``).

    TODO: Pass 2 (`bq."ds"."tbl"`) — and the Databricks `dbx.` path pass in
    `connectors/databricks/remote.py::rewrite_to_native` — still run on
    UNMASKED SQL, so a path-shaped string literal is rewritten too.
    """
    out = sql

    # Pass 1: bare-name rewrite. Build a single alternation regex sorted
    # longest-first, with a function-replacement that looks the matched
    # name up in a case-insensitive dict. Single-pass means freshly
    # inserted backticked text isn't re-scanned, fixing the
    # project-ID-contains-name corruption (Devin Review on query.py:464).
    #
    # Issue #201: split the SQL on `…` segments and rewrite ONLY in the
    # outside-backtick chunks. Without this, a user-supplied full backtick
    # path like ``\\`<project>.<dataset>.unit_economics\\``` whose final
    # segment matches a registered bare name would have the bare-name
    # regex fire INSIDE the backticks (since `\\b` treats both `.` and
    # `` ` `` as non-word boundaries), producing malformed nested
    # backticks. Splitting confines the rewrite to user identifier
    # positions where bare-name resolution is the intended behaviour.
    if name_lookups:
        # Map name (lower-cased) → backticked target. Names are
        # case-insensitive on the input side per the existing helper
        # contract (see test_rewrite_helper_is_case_insensitive_on_bare_names).
        # Entries are ``(name, bucket, source_table)`` or, when the registry
        # row carries a ``bq_fqn`` (v51, issue #343), the 4-tuple
        # ``(name, dataset, table, project)`` whose project overrides the
        # single configured one for that row only. A ``None`` override and
        # the legacy 3-tuple both fall back to ``project``.
        name_to_target: dict[str, str] = {}
        for entry in name_lookups:
            name, bucket, source_table = entry[0], entry[1], entry[2]
            row_project = entry[3] if len(entry) > 3 else None
            target_project = row_project or project
            name_to_target[name.lower()] = f"`{target_project}.{bucket}.{source_table}`"

        # The substitution itself — single-pass alternation, outside-backtick
        # only, keyword-named entries anchored to a table-reference position —
        # is `rewrite_bare_names` in `src/remote_engines.py`. It moved there
        # when Databricks needed the identical rewrite against a different
        # target syntax; every hazard it guards against (and the issue that
        # found each one) is documented at the definition.
        out = rewrite_bare_names(out, name_to_target, dialect="bigquery")

    return _rewrite_bq_paths_to_native(out, project)


def _rewrite_bq_paths_to_native(sql: str, project: str) -> str:
    def _bq_path_repl(m: re.Match) -> str:
        ds = m.group(1).strip('"')
        tbl = m.group(2).strip('"')
        return f"`{project}.{ds}.{tbl}`"

    return BQ_PATH.sub(_bq_path_repl, sql)


def _rewrite_user_sql_for_bq_dry_run(
    sql: str,
    name_lookups: list,
    project: str,
) -> str:
    """Rewrite user SQL from DuckDB-flavor to BQ-native so a single
    `_bq_dry_run_bytes` call can estimate scan size for the EXACT query
    the user submitted (issue #171). Thin wrapper around the shared
    core; kept as a stable name for callers in /api/query's cap-guard.
    """
    return _rewrite_bq_table_refs_to_native(sql, name_lookups, project)


def _rewrite_user_sql_for_bigquery_query(
    user_sql: str,
    conn: duckdb.DuckDBPyConnection,
) -> tuple[str, bool]:
    """Rewrite user SQL so the entire query ships to BQ as a single
    ``bigquery_query(<project>, <inner-sql>)`` call.

    Thin wrapper over :func:`_bq_remote_execution_plan` preserving the
    long-standing ``(rewritten_sql, did_rewrite)`` return shape used by
    ``execute_query`` and this module's tests. Callers that also need the
    labeled ``client.query`` path (cost attribution, #752) use
    ``_bq_remote_execution_plan`` directly to get the BQ-native inner SQL and
    billing project.
    """
    rewritten, did_rewrite, _billing_project, _inner_sql = _bq_remote_execution_plan(user_sql, conn)
    return rewritten, did_rewrite


_DOLLAR_TAG_OCCURRENCE_RE = re.compile(r"(?=\$bqq_inner(?:_(\d+))?\$)")


def _dollar_tag(index: int) -> str:
    return "$bqq_inner$" if index == 0 else f"$bqq_inner_{index}$"


def _dollar_quote(body: str) -> str:
    used = {match.group(1) or "" for match in _DOLLAR_TAG_OCCURRENCE_RE.finditer(body)}
    index = 0
    while True:
        if (str(index) if index else "") not in used:
            tag = _dollar_tag(index)
            if (body[-len(tag) :] + tag).find(tag) == min(len(body), len(tag)):
                return tag + body + tag
        index += 1


def _bq_remote_execution_plan(
    user_sql: str,
    conn: duckdb.DuckDBPyConnection,
) -> tuple[str, bool, str | None, str | None]:
    """Plan how a remote (BQ) SELECT should execute.

    Returns ``(rewritten_sql, did_rewrite, billing_project, inner_sql)``:

    - ``rewritten_sql`` — the DuckDB ``SELECT * FROM bigquery_query(...)`` form
      for the extension path (equals ``user_sql`` when ``did_rewrite`` is False).
    - ``did_rewrite`` — whether the whole query could be pushed to BQ.
    - ``billing_project`` / ``inner_sql`` — the BQ execution/billing project and
      the BQ-native inner SQL, populated **only** when ``did_rewrite`` is True.
      They let a caller run the billable job via
      ``connectors.bigquery.access.run_bq_query_to_arrow`` (labeled
      ``client.query``, #752) instead of the unlabeled DuckDB
      ``bigquery_query()`` extension. ``None`` when not rewritten.

    When ``did_rewrite`` is
    ``False``, the caller MUST execute the original ``user_sql`` via the
    ATTACH-catalog path (slow but correct); the rewriter is conservative
    on purpose — wrapping cross-source queries in ``bigquery_query()``
    would silently lose the local-side data.

    Why this matters
    ----------------
    The orchestrator's master view (``CREATE VIEW name AS SELECT * FROM
    bigquery.<bucket>.<source_table>``) does not push WHERE / projections
    into BQ when DuckDB resolves the query — the BQ extension opens a
    Storage Read API session over the entire table, which on multi-100M-row
    tables is 50-100× slower than letting BQ run the query server-side.
    Wrapping the user's SQL in ``bigquery_query('<project>', '<inner>')``
    makes the BQ extension issue a ``jobs.query`` instead, with full
    predicate pushdown.

    Skip rules (returns ``(user_sql, False)``)
    ------------------------------------------
    1. No registered ``query_mode='remote'`` BQ row referenced in the SQL.
       Nothing to rewrite — original SQL passes through unchanged.
    2. User SQL already contains ``bigquery_query(`` — never double-wrap.
       (The /api/query keyword denylist also blocks this in production;
       defensive guard for callers in other contexts.)
    3. SQL also references a non-BQ master view (Keboola/Jira local-mode
       table). Wrapping would lose those references — fall through to
       ATTACH-catalog so the cross-source query still runs.
    4. ``get_bq_access()`` returns the unconfigured sentinel
       (``data == ''``). No project to fill into ``bigquery_query()``.

    Edge cases preserved by design
    ------------------------------
    - CTEs / sub-queries referencing BQ tables: the table-name rewrite
      happens at every match position, then the whole SQL is wrapped in
      one ``bigquery_query()``. BQ supports CTEs, so this works.
    - Multiple BQ tables, same project: combined into ONE wrap (single
      jobs.query). DuckDB's BQ extension doesn't support multi-project
      JOINs in a single ``bigquery_query()`` call today; if/when the
      registry grows per-table source_project, this helper would need to
      gate on cross-project mixing.
    - ``bq."ds"."tbl"`` direct paths: rewritten to BQ-native backticks
      via the same shared core as dry-run.
    """
    # Skip 2: don't double-wrap. Cheap pre-check before any registry I/O.
    if "bigquery_query(" in user_sql.lower():
        return user_sql, False, None, None

    # Find all referenced BQ remote-mode rows (bare-name + direct bq.path).
    # Mirrors the non-RBAC parts of `_bq_guardrail_inputs`. Issue #201:
    # bare-name regex must run against a backtick-masked copy so a
    # registered name like ``orders`` doesn't false-positive when it
    # appears as the table segment of a user-supplied full backtick path
    # like ``\\`<project>.<dataset>.orders\\```. Without masking, the
    # cross-source check below would falsely conclude the SQL touches
    # both BQ-remote and local sources, dropping every backtick-path
    # query into the 50-100× slower ATTACH-catalog fallback. Devin
    # Review on PR #208.
    sql_lower = user_sql.lower()
    bigquery_reads = _bigquery_name_reading(sql_lower)
    name_lookups: list = []
    seen_paths: set = set()

    try:
        repo = table_registry_repo()
        bq_rows = repo.list_by_source("bigquery")
        all_rows = repo.list_all()
    except Exception:
        # Registry read failure — let the original SQL run through the
        # ATTACH-catalog path. The handler's generic error path will
        # surface anything user-visible.
        return user_sql, False, None, None

    # Multi-project guard (devil's-advocate R1 finding #5): rows resolve
    # under the single `bq.projects.data` project UNLESS they carry a
    # `bq_fqn` (v51, issue #343), which pins their own project explicitly
    # and is honored per-row via `_bq_row_target` below.
    #
    # `bucket` remains the one place an *implicit* cross-project leak could
    # hide: a bucket containing `.` (e.g. `other_prj.dataset`) suggests the
    # operator encoded a project prefix into the bucket name, and wrapping
    # that under our project would silently target the wrong one.
    # Conservative skip: any BQ row whose bucket contains `.` aborts the
    # rewrite, falling through to the legacy ATTACH-catalog path which uses
    # whatever resolution the operator's _remote_attach configured. Rows
    # that need a different project should set `bq_fqn` instead.
    for r in bq_rows:
        if (r.get("query_mode") or "") != "remote":
            continue
        bucket = r.get("bucket")
        source_table = r.get("source_table")
        name = r.get("name")
        if not (bucket and source_table and name):
            continue
        if "." in str(bucket):
            # Project-qualified bucket — can't safely wrap under our
            # single-project assumption. Bail out completely so we don't
            # mix rewritten and non-rewritten BQ paths in one query.
            return user_sql, False, None, None
        # Issue #1322: a bare `\bname\b` match also fires on the keyword
        # half of ORDER BY / GROUP BY / PARTITION BY when a registered
        # table is named after one of those keywords (e.g. `order`), which
        # then corrupts the rewriter's substitution downstream. Reuse the
        # same compiled pattern the RBAC name guards use — it already
        # suppresses a name immediately followed by " by" via a negative
        # lookahead, since no real reference can occupy that position
        # (DuckDB/BQ both reject a bare `by` as an identifier).
        if bigquery_reads(str(name).lower()):
            key = (bucket.lower(), source_table.lower())
            if key not in seen_paths:
                seen_paths.add(key)
            ds, tbl, row_project = _bq_row_target(r)
            name_lookups.append((str(name), ds, tbl, row_project))

    # Direct bq."ds"."tbl" references — pull the registered (bucket,
    # source_table) pair so the inner SQL receives a backticked BQ-native
    # path. Mismatched / unregistered paths are caught upstream by the
    # guardrail; here we just collect the mappings the rewriter needs.
    direct_paths: set[tuple[str, str]] = set()
    for m in BQ_PATH.finditer(user_sql):
        bucket_raw = m.group(1).strip('"')
        source_table_raw = m.group(2).strip('"')
        direct_paths.add((bucket_raw, source_table_raw))

    # Issue #363: full backtick BQ paths (`<project>.<dataset>.<table>`) are
    # already BQ-native syntax — DuckDB can't parse backtick quoting locally.
    # When the user SQL uses only backtick paths (no bare names, no bq.ds.tbl),
    # both name_lookups and direct_paths stay empty and Skip 1 fires, sending
    # the backtick SQL to analytics.execute() → "syntax error at or near `"`.
    # Detect them here so the SQL still gets wrapped in bigquery_query().
    # _rewrite_bq_table_refs_to_native already preserves backtick segments
    # verbatim (backtick-split pass 1), so no additional rewrite is needed.
    has_backtick_paths = bool(_BACKTICK_FULL_PATH.search(user_sql))

    if not name_lookups and not direct_paths and not has_backtick_paths:
        # Skip 1: no BQ tables referenced.
        return user_sql, False, None, None

    # Skip 3: cross-source query (BQ + local-mode). If user SQL also
    # references a non-BQ master view, we can't push the whole thing to
    # BQ — DuckDB needs to do the join.
    references_without_noise = NameReferences(_mask_backticks(_mask_sql_noise(user_sql).lower()))
    bq_names_lc = {str(entry[0]).lower() for entry in name_lookups}
    for r in all_rows:
        st = (r.get("source_type") or "").lower()
        qm = (r.get("query_mode") or "").lower()
        if st == "bigquery" and qm == "remote":
            continue  # already handled
        name = r.get("name")
        if not name:
            continue
        name_lc = str(name).lower()
        if name_lc in bq_names_lc:
            # Same name registered both BQ-remote and local? Pathological;
            # skip as a safety measure.
            return user_sql, False, None, None
        # Issue #1322: same keyword-collision suppression as the bare-name
        # pass above — a local-mode table named e.g. `order` must not make
        # every BQ query containing an innocent `ORDER BY` fall back to the
        # slower ATTACH-catalog path.
        if name_lc in references_without_noise:
            logger.info(
                "rewrite_skip_cross_source: user SQL references both "
                "BQ-remote and local-mode tables; falling back to "
                "ATTACH-catalog path",
            )
            return user_sql, False, None, None

    # Skip 4: BQ project not configured.
    try:
        bq = get_bq_access()
        data_project = bq.projects.data
        # The first arg to `bigquery_query()` is the **execution / billing**
        # project — the project under which the BQ job runs and is billed.
        # In cross-project deployments the SA may only have
        # `serviceusage.services.use` on the billing project, so passing
        # the data project there returns 403 USER_PROJECT_DENIED. Match
        # the convention used everywhere else in the codebase (v2_scan /
        # v2_sample / v2_schema / extractor): backtick paths use the
        # **data** project, `bigquery_query()` first-arg uses the
        # **billing** project. For single-project deploys the two are
        # identical so the fix is a no-op there.
        billing_project = bq.projects.billing or data_project
    except Exception:
        return user_sql, False, None, None
    if not data_project:
        return user_sql, False, None, None

    _assert_googlesql_reading_agrees(user_sql)

    # Rewrite identifiers using the DATA project — backtick paths
    # `<data-project>.<dataset>.<table>` resolve to the same logical
    # source no matter which project bills the query.
    inner_sql = _rewrite_bq_table_refs_to_native(user_sql, name_lookups, data_project)

    quoted_inner = _dollar_quote(inner_sql)
    escaped_billing_project = escape_sql_string_literal(billing_project)
    rewritten = f"SELECT * FROM bigquery_query('{escaped_billing_project}', {quoted_inner})"
    return rewritten, True, billing_project, inner_sql


# ---------------------------------------------------------------------------
# Task 10 -- BigQuery arm: transpile, named params, ordering, fail-closed
# (design §7). A query touching a policied `query_mode='remote'` table
# cannot use the `bigquery_query()` push-down above at all (§7.1: its
# dollar-quoted payload has no bind mechanism, so `$user_groups` would
# either blow up with a DuckDB parameter-count mismatch or -- worse, when
# the policy needs no bind value -- silently ship the UNFILTERED original
# query with a 200). Both `execute_query` and `run_remote_select_to_arrow`
# route a policied-and-otherwise-pushable query through
# `_execute_policied_remote_bq` instead, which never falls back to either
# the push-down or an unfiltered execution on failure (§7.4/§17).
# ---------------------------------------------------------------------------


def _bq_policied_execution_sql(
    sql: str,
    principal,
    bq,
    *,
    name_lookups: list,
) -> tuple[str, dict, list[str]]:
    """Build the final, executable BigQuery-native SQL for a query that
    touches a policied `query_mode='remote'` table (§7.1-§7.3).

    Returns `(bq_sql, params, policied_table_ids)` -- `params` are the
    RAW identity values (§6.2), not yet BigQuery `QueryParameter` objects;
    convert via `bq_query_parameters_from_policy_params` before binding.
    Raises `PolicyNameCollision` / `PolicyIdentityUnresolvable` /
    `PolicyError` exactly like `rewrite_sql` -- callers map these the
    same way they already map the `dialect='duckdb'` call's exceptions.
    """
    data_project = bq.projects.data
    spliced_sql, params, policied_table_ids = rewrite_sql(
        _rewrite_bq_paths_to_native(sql, data_project),
        principal,
        resolve=functools.partial(_bq_policied_relation, data_project=data_project),
        dialect="bigquery",
    )
    bq_sql = _rewrite_bq_table_refs_to_native(spliced_sql, name_lookups, data_project)
    return bq_sql, params, policied_table_ids


def _bq_policied_relation(table_id: str, principal, *, data_project: str):
    relation = policied_relation(table_id, principal, dialect="bigquery")
    if not relation.policied:
        return relation
    return dataclasses.replace(
        relation, relation_sql=_bq_policy_body_to_native(relation.relation_sql, relation.table_id, data_project)
    )


def _bq_policy_body_to_native(body_sql: str, table_id: str, data_project: str) -> str:
    named = _table_reference_names(body_sql.lower())
    if named is None:
        logger.warning("bigquery policy of %s: the transpiled body names no table Agnes can read", table_id)
        raise PolicyError(table_id)
    ctes = _bq_cte_names(body_sql)
    if ctes is None or named & ctes:
        logger.warning("bigquery policy of %s defines a CTE named after a table it reads", table_id)
        raise PolicyError(table_id)
    rows: dict[str, list[dict]] = {}
    for row in table_registry_repo().list_by_source("bigquery"):
        name = str(row.get("name") or "").lower()
        readable = (row.get("query_mode") or "") == "remote"
        if name in named and readable and (row.get("id") == table_id or row.get("policy_mapping")):
            rows.setdefault(name, []).append(row)
    lookups = []
    for name in sorted(named):
        matches = rows.get(name, [])
        target = _bq_row_target(matches[0]) if len(matches) == 1 else None
        if target is None or not _bq_addressable(*target):
            logger.warning(
                "bigquery policy of %s names %r, which is not this table or exactly one remote BigQuery mapping table",
                table_id,
                name,
            )
            raise PolicyError(table_id)
        lookups.append((name, *target))
    return _rewrite_bq_table_refs_to_native(body_sql, lookups, data_project)


def _bq_cte_names(sql: str) -> frozenset[str] | None:
    import sqlglot
    from sqlglot import exp

    try:
        statement = sqlglot.parse_one(sql, read="bigquery")
    except (sqlglot.errors.SqlglotError, RecursionError, ValueError):
        return None
    return frozenset(c.alias_or_name.lower() for c in statement.find_all(exp.CTE) if c.alias_or_name)


def _bq_addressable(dataset: str, table: str, project: str | None) -> bool:
    from src.identifier_validation import validate_quoted_identifier

    parts = [(dataset, "dataset"), (table, "table"), *([(project, "project")] if project else [])]
    if "." in dataset or "." in table:
        return False
    return all(value and validate_quoted_identifier(value, kind) for value, kind in parts)


def _execute_policied_remote_bq(
    sql: str,
    principal,
    bq,
    *,
    name_lookups: list,
    labels: dict,
    outer_limit: int | None = None,
    expected_ids=None,
    timeout_s: float | None = None,
    max_bytes_billed: int | None = None,
    job_info_out: dict | None = None,
    dry_run_set: list | None = None,
    dry_run: bool = False,
    consume: Callable[[Any], Any] | None = None,
):
    """Execute a query that touches a policied `query_mode='remote'` table
    directly against the BigQuery jobs API (§7.1) -- never through the
    `bigquery_query()` DuckDB-extension push-down, and never falling back
    to an unfiltered execution when this fails (§7.4/§17): ANY exception
    past the `rewrite_sql`/collision-detection step -- building the query
    parameters or the BQ job itself -- becomes a table-scoped `PolicyError`
    rather than propagating the raw engine detail (§16's rule that a
    `policy_error` never quotes the underlying message, which for a BQ
    rejection can otherwise echo literal identifiers from the policy body).

    `outer_limit`, when given, wraps the final SQL in an outer
    `LIMIT <outer_limit>` -- mirroring the non-policied push-down's
    `_bqq_outer` wrap -- so a preview-sized caller (`/api/query`) doesn't
    materialise an entire remote table into the worker process. `None`
    for a caller that wants the full, uncapped result (the
    snapshot-materialize path, `run_remote_select_to_arrow`).

    `timeout_s` (a caller's deadline; `None` for everyone but the artifacts
    refresh) is handed to the BigQuery job itself -- see
    `run_bq_query_to_arrow`. Its expiry is the one failure that is NOT
    flattened into a `PolicyError`: `BqQueryTimeout` names only the deadline,
    so it cannot quote the policy body, and the caller answers it like any
    interrupted query.

    Returns the full `pyarrow.Table` (labeled cost-attribution job, #752
    -- same shape `run_bq_query_to_arrow` always returns); callers needing
    a column/row/cutoff triple convert via `arrow_rows`.
    """
    bq_sql, policy_params, policied_table_ids = _bq_policied_execution_sql(
        sql, principal, bq, name_lookups=name_lookups
    )
    # The BigQuery transpile happens inside that second `rewrite_sql`. Its
    # PolicyError propagates now (#1979 — the resolution loop swallows only
    # `PolicyUnknownTable`), but the positive invariant stays: any way a table
    # drops out of `policied_table_ids` between the two passes leaves `bq_sql`
    # as the caller's own unfiltered statement. Same invariant as the
    # Databricks arm.
    _assert_policy_substitution_complete(expected_ids, policied_table_ids)
    if outer_limit is not None:
        bq_sql = f"SELECT * FROM ({terminate_subquery_body(bq_sql)}) AS _bqq_policy_outer LIMIT {int(outer_limit)}"

    query_parameters = bq_query_parameters_from_policy_params(policy_params)
    from connectors.bigquery import delegated as _sa_bq

    delegated = isinstance(bq, _sa_bq.UserBqAccess)
    if not delegated:
        bq_references.assert_service_statement(principal, bq, bq_sql, labels=labels, query_parameters=query_parameters)
    if dry_run:
        return bq_sql
    try:
        if delegated:
            table, _job_info = _sa_bq.run_user_query_to_arrow(
                bq,
                bq_sql,
                query_parameters=query_parameters,
                labels=labels,
                max_bytes_billed=max_bytes_billed,
                timeout_s=timeout_s,
            )
        elif consume is not None:
            table, _job_info = run_bq_query_to_arrow_stream(
                bq,
                bq_sql,
                query_parameters=query_parameters,
                labels=labels,
            )
        else:
            table, _job_info = run_bq_query_to_arrow(
                bq,
                bq_sql,
                query_parameters=query_parameters,
                labels=labels,
                timeout_s=timeout_s,
            )
        if consume is not None:
            table = consume(table)
    except (BqQueryTimeout, SourceAccessRefusal, SpoolStorageError):
        raise
    except Exception as exc:
        if delegated:
            mapped = _passthrough_bq_failure(exc, bq, dry_run_set or [], max_bytes_billed)
            if mapped is not None:
                raise mapped from exc
        raise PolicyError(next(iter(policied_table_ids), "unknown")) from exc
    if job_info_out is not None:
        job_info_out.update(_job_info or {})
    return table


def _materialize_databricks_select(
    sql: str,
    sql_lower: str,
    conn,
    user,
    allowed,
    *,
    quota,
    policied_table_ids,
    policy_info: dict | None,
    estimate_only: bool = False,
):
    """Materialize a Databricks SELECT to a full ``pyarrow.Table`` for
    ``agnes snapshot create --from-query``.

    Shares the planner with the interactive path — same registry gate, same
    RBAC, same cross-source refusal, same policy substitution — and differs in
    exactly two ways, both because a snapshot is a materialize and not a
    preview: no ``LIMIT n + 1`` wrap (the caller wants every row the predicate
    selects), and the size bound is the scan endpoint's own
    ``api.scan.max_result_bytes`` rather than the interactive remote-query cap.
    """
    from app.api.v2_scan import _databricks_scan_timeout_s, _max_result_bytes
    from connectors.databricks.remote import DatabricksRemoteError, execute_scan_to_arrow

    plan = _databricks_remote_plan(sql, sql_lower, conn, user, allowed)
    if plan is None:
        # `resolve_single_engine` said databricks, so the only way the planner
        # declines is the ATTACH path having a local view for every row — in
        # which case this is an ordinary local query and the caller's own
        # DuckDB branch handles it.
        return None
    if policied_table_ids:
        try:
            _apply_databricks_policies(plan, sql, user, expected_ids=policied_table_ids)
        except PolicyNameCollision as exc:
            raise HTTPException(
                status_code=400,
                detail={"reason": "policy_name_collision", "table": exc.table_id, "fix": "rename your CTE"},
            ) from exc
        except PolicyIdentityUnresolvable as identity_exc:
            raise HTTPException(status_code=403, detail=identity_exc.detail()) from identity_exc
        except PolicyError as exc:
            raise HTTPException(status_code=500, detail={"reason": "policy_error", "table": exc.table_id}) from exc
        if policy_info is not None:
            policy_info["policied_table_ids"] = list(policied_table_ids)

    user_id = _quota_key(user)
    try:
        if estimate_only:
            return _estimate_databricks_select(plan, quota=quota, user_id=user_id)
        with quota.acquire(user=user_id):
            table = execute_scan_to_arrow(
                plan["sql"],
                settings=plan["settings"],
                cap_bytes=_max_result_bytes(),
                timeout_s=_databricks_scan_timeout_s(),
                parameters=plan.get("parameters") or None,
            )
            # A snapshot is written to disk and queried later, so a masking
            # policy that leaked a plaintext duplicate here would outlive the
            # request that made it.
            _assert_databricks_policy_columns_unique(plan, table.column_names)
            return table
    except PolicyError as exc:
        raise HTTPException(status_code=500, detail={"reason": "policy_error", "table": exc.table_id}) from exc
    except QuotaExceededError as exc:
        raise HTTPException(
            status_code=429,
            detail={
                "reason": _ESTIMATE_QUOTA_REASONS.get(exc.kind, "concurrent_scans_exceeded"),
                "kind": exc.kind,
                "current": exc.current,
                "limit": exc.limit,
                "retry_after_seconds": exc.retry_after_seconds,
            },
        ) from exc
    except DatabricksRemoteError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc


@dataclasses.dataclass(frozen=True)
class RemoteSelectEstimate:
    engine: str
    scan_bytes: int | None
    result_rows: int | None = None


def _estimate_databricks_select(plan: dict, *, quota, user_id: str) -> RemoteSelectEstimate:
    from app.api.v2_scan import _databricks_estimate_timeout_s
    from connectors.databricks.remote import execute_scan_to_arrow

    count_sql = f"SELECT COUNT(*) AS n FROM ({terminate_subquery_body(plan['sql'])}) AS _agnes_estimate"
    quota.check_daily_budget(user=user_id)
    quota.check_daily_estimates(user=user_id)
    with quota.acquire(user=user_id):
        quota.record_estimate(user=user_id)
        counted = execute_scan_to_arrow(
            count_sql,
            settings=plan["settings"],
            cap_bytes=0,
            timeout_s=_databricks_estimate_timeout_s(),
            parameters=plan.get("parameters") or None,
        )
    quota.record_bytes(user=user_id, n=int(counted.nbytes or 0))
    values = counted.column("n").to_pylist() if counted.num_rows else []
    return RemoteSelectEstimate(engine="databricks", scan_bytes=None, result_rows=int(values[0] or 0) if values else 0)


def _estimate_remote_select(
    sql: str,
    user,
    bq,
    conn,
    allowed,
    *,
    engine: str | None,
    dry_run_set: list,
    name_lookups: list,
    policied_table_ids: list,
    bq_routing,
    attach_engine: str | None = None,
) -> RemoteSelectEstimate:
    if not (dry_run_set or engine == "bigquery"):
        if attach_engine:
            return RemoteSelectEstimate(engine=attach_engine, scan_bytes=None)
        return RemoteSelectEstimate(engine="local", scan_bytes=0)
    _assert_googlesql_reading_agrees(sql)
    labels = job_labels_for(user, "scan")
    with bq_references.statement_scope():
        _execution_sql, did_rewrite, _billing_project, _inner_sql = bq_routing.execution_plan()
        if did_rewrite and policied_table_ids:
            try:
                bq_sql, policy_params, substituted = _bq_policied_execution_sql(
                    sql, user, bq, name_lookups=name_lookups
                )
                _assert_policy_substitution_complete(policied_table_ids, substituted)
            except PolicyNameCollision as exc:
                raise HTTPException(
                    status_code=400,
                    detail={"reason": "policy_name_collision", "table": exc.table_id, "fix": "rename your CTE"},
                ) from exc
            except PolicyIdentityUnresolvable as identity_exc:
                raise HTTPException(status_code=403, detail=identity_exc.detail()) from identity_exc
            except PolicyError as exc:
                _raise_user_sql_policy_error(exc, sql, conn, user, allowed)
            query_parameters = bq_query_parameters_from_policy_params(policy_params)
            from connectors.bigquery import delegated as _sa_bq

            if not isinstance(bq, _sa_bq.UserBqAccess):
                bq_references.assert_service_statement(
                    user, bq, bq_sql, labels=labels, query_parameters=query_parameters
                )
            dry_run = bq_references.service_dry_run(bq, bq_sql, labels=labels, query_parameters=query_parameters)
            return RemoteSelectEstimate(engine="bigquery", scan_bytes=int(dry_run.bytes))
        rewritten = _rewrite_user_sql_for_bq_dry_run(sql, name_lookups, bq.projects.data)
        return RemoteSelectEstimate(
            engine="bigquery",
            scan_bytes=int(_bq_dry_run_bytes(bq, rewritten, user=user, agent_name="scan")),
        )


def _view_targets_in(dry_run_set: list) -> list[str]:
    """Return registry IDs from ``dry_run_set`` whose ``bq_metadata_cache``
    row classifies them as ``VIEW`` or ``MATERIALIZED VIEW``.

    Used to enrich the ``remote_scan_too_large`` error message: when the
    target is a view, BigQuery does NOT push ``LIMIT`` into the view body,
    so a `SELECT * FROM <view> LIMIT 1` still scans the full underlying
    tables. Telling the analyst that explicitly saves them from retrying
    with the same query expecting different results.

    Best-effort: any lookup failure returns ``[]`` so the original error
    message still ships. The catalog is the source of truth for entity_type;
    if the bq_metadata_cache hasn't been refreshed yet for a table, that
    table is silently skipped (we just won't add the VIEW hint for it).
    """
    if not dry_run_set:
        return []
    try:
        # Route through the repo factory (backend-agnostic): a raw JOIN on the
        # always-DuckDB system connection comes back empty on a Postgres
        # instance, so bq_metadata_cache / table_registry would be invisible and
        # the VIEW hint would silently never fire.
        from src.repositories import bq_metadata_cache_repo, table_registry_repo

        wanted = {(b, t) for b, t, _ in dry_run_set}
        target_ids = {
            r["id"] for r in table_registry_repo().list_all() if (r.get("bucket"), r.get("source_table")) in wanted
        }
        if not target_ids:
            return []
        view_types = {"VIEW", "MATERIALIZED VIEW"}
        return [
            r["table_id"]
            for r in bq_metadata_cache_repo().list_all()
            if r.get("table_id") in target_ids and r.get("entity_type") in view_types
        ]
    except Exception:
        return []


_CROSS_SOURCE_PASSTHROUGH_HINT = (
    "Query BigQuery tables on their own; joins with local tables are not available when "
    "BigQuery runs under your own identity."
)


_PASSTHROUGH_SCAN_SUGGESTION = (
    "BigQuery stopped this query at the scan cap before it ran. Select only the columns you "
    "need and add a WHERE filter on the partition or clustering columns (see `agnes schema "
    "<table>`), then retry."
)


@dataclasses.dataclass(frozen=True, slots=True)
class _Passthrough:
    bq: object
    inner_sql: str | None
    max_bytes_billed: int | None


def _passthrough_bq_or_none(
    user,
    http_request,
    *,
    rows: list[dict],
    routing: _BqRouting | None = None,
    quota_user_id: str | None = None,
    shared_identity: bool = False,
) -> _Passthrough | None:
    if _bigquery_enforcement_of(rows, user) != "passthrough":
        return None
    from app.auth.session_binding import acting_user_id, request_chat_session_id
    from connectors.bigquery import delegated as _sa_bq
    from src.source_access.session_origin import assert_session_reads_as_person

    if quota_user_id is not None:
        _check_daily_budget_http(_build_quota_tracker(), quota_user_id)
    if shared_identity:
        raise SourceAccessRefusal(
            "passthrough_path_unsupported",
            hint=SHARED_IDENTITY_HINT,
            user_id=acting_user_id(user),
            variant="shared_identity",
        )

    inner_sql: str | None = None
    if routing is not None:
        _rewritten, did_rewrite, _billing, inner_sql = routing.execution_plan()
        if not did_rewrite or inner_sql is None:
            raise SourceAccessRefusal(
                "cross_source_passthrough_unsupported",
                status_code=400,
                hint=_CROSS_SOURCE_PASSTHROUGH_HINT,
                user_id=acting_user_id(user),
            )
    assert_session_reads_as_person(http_request, user)
    bq = _sa_bq.user_bq_access(user, session_id=request_chat_session_id(http_request, user))
    cap = _default_remote_query_cap_bytes()
    return _Passthrough(bq=bq, inner_sql=inner_sql, max_bytes_billed=cap if cap > 0 else None)


def _passthrough_bq_failure(exc: BaseException, bq, dry_run_set: list, max_bytes_billed: int | None):
    from connectors.bigquery import delegated as _sa_bq

    tables = [f"{b}.{t}" for b, t, _ in dry_run_set]
    refusal = _sa_bq.map_user_bigquery_error(
        exc,
        bq,
        object_hint=tables[0] if len(tables) == 1 else None,
    )
    if refusal is not None:
        return refusal
    if _sa_bq.is_bytes_billed_limit_exceeded(exc):
        return HTTPException(
            status_code=400,
            detail={
                "reason": "remote_scan_too_large",
                "scan_bytes": None,
                "limit_bytes": max_bytes_billed,
                "tables": tables,
                "view_targets": _view_targets_in(dry_run_set),
                "suggestion": _PASSTHROUGH_SCAN_SUGGESTION,
            },
        )
    return None


def _scan_cap_suggestion(view_targets: list[str]) -> str:
    if view_targets:
        return (
            f"Target(s) {', '.join(view_targets)} are VIEW or "
            "MATERIALIZED VIEW. BigQuery does not push `LIMIT` "
            "into the view body — `SELECT * FROM <view> LIMIT 1` "
            "still runs the full underlying scan. Use "
            "`agnes snapshot create <id> --select <cols> --where "
            "<predicate>` to bound the scan, then query the "
            "snapshot locally."
        )
    return (
        "Use `agnes snapshot create <id> --select <cols> "
        "--where <predicate> --estimate` to materialize a "
        "filtered subset, then query the snapshot locally."
    )


def _names_attach_only_remote_row(sql_lower: str) -> bool:
    references = NameReferences(sql_lower)
    for row in table_registry_repo().list_all():
        if row.get("query_mode") != "remote" or row.get("source_type") in ("bigquery", "databricks"):
            continue
        name = str(row.get("name") or "").lower()
        if name and name in references:
            return True
    return False


def _run_service_pushdown(
    inner_sql: str,
    user,
    *,
    dry_run_set: list,
    outer_limit: int,
    timeout_s: float | None,
):
    from connectors.bigquery import delegated as _sa_bq

    bq = get_bq_access()
    cap_bytes = _default_remote_query_cap_bytes()
    bq_sql = f"SELECT * FROM ({terminate_subquery_body(inner_sql)}) AS _bqq_outer LIMIT {int(outer_limit)}"
    try:
        return run_bq_query_to_arrow(
            bq,
            bq_sql,
            labels=job_labels_for(user, "query"),
            timeout_s=timeout_s,
            max_bytes_billed=cap_bytes if cap_bytes > 0 else None,
        )
    except BqQueryTimeout:
        raise
    except BqAccessError as exc:
        if _sa_bq.is_bytes_billed_limit_exceeded(exc):
            raise HTTPException(
                status_code=400,
                detail={
                    "reason": "remote_scan_too_large",
                    "scan_bytes": sum(b for _, _, b in dry_run_set) or None,
                    "limit_bytes": cap_bytes,
                    "tables": [f"{b}.{t}" for b, t, _ in dry_run_set],
                    "view_targets": _view_targets_in(dry_run_set),
                    "suggestion": _scan_cap_suggestion(_view_targets_in(dry_run_set)),
                },
            ) from exc
        if exc.kind == "bq_bad_request" and _looks_like_bq_rewrite_parse_error(exc):
            raise
        raise HTTPException(
            status_code=400 if exc.kind == "bq_bad_request" else 502,
            detail={"kind": exc.kind, "message": exc.message, **(exc.details or {})},
        ) from exc


def _run_passthrough_select(
    passthrough: _Passthrough,
    sql: str,
    user,
    *,
    name_lookups: list,
    policied_table_ids,
    dry_run_set: list,
    outer_limit: int | None,
    timeout_s: float | None = None,
):
    from connectors.bigquery import delegated as _sa_bq

    configured = _sa_bq.query_timeout_s()
    timeout_s = min((t for t in (timeout_s, configured) if t is not None), default=None)
    labels = job_labels_for(user, "query")
    if policied_table_ids:
        job_info: dict = {}
        table = _execute_policied_remote_bq(
            sql,
            user,
            passthrough.bq,
            name_lookups=name_lookups,
            labels=labels,
            outer_limit=outer_limit,
            expected_ids=policied_table_ids,
            timeout_s=timeout_s,
            max_bytes_billed=passthrough.max_bytes_billed,
            job_info_out=job_info,
            dry_run_set=dry_run_set,
        )
        return table, job_info
    if passthrough.inner_sql is None:
        raise SourceAccessRefusal(
            "passthrough_path_unsupported", user_id=getattr(passthrough.bq, "user_id", None), variant="not_pushed_down"
        )
    bq_sql = passthrough.inner_sql
    if outer_limit is not None:
        bq_sql = f"SELECT * FROM ({terminate_subquery_body(bq_sql)}) AS _bqq_outer LIMIT {int(outer_limit)}"
    try:
        return _sa_bq.run_user_query_to_arrow(
            passthrough.bq,
            bq_sql,
            labels=labels,
            max_bytes_billed=passthrough.max_bytes_billed,
            timeout_s=timeout_s,
        )
    except (BqQueryTimeout, SourceAccessRefusal):
        raise
    except Exception as exc:
        mapped = _passthrough_bq_failure(exc, passthrough.bq, dry_run_set, passthrough.max_bytes_billed)
        if mapped is not None:
            raise mapped from exc
        raise


@contextlib.contextmanager
def _bq_quota_and_cap_guard(
    *,
    user_id: str,
    user: dict | None = None,
    dry_run_set: list,
    name_lookups: list,
    sql: str,
    user_bq=None,
    enforce_cap: bool = True,
):
    """Pre-flight check + dry-run + cap enforcement for /api/query BQ paths.

    Context-manager shape (Devin Review #5 on PR #168). Earlier implementation
    ran the dry-run + cap check inside `with quota.acquire(user_id):`, then
    returned — releasing the concurrent slot BEFORE the actual BQ-touching
    `analytics.execute(...)` ran. Spec §4.3.3 wants execute to be inside the
    slot so the per-user concurrent cap actually limits BQ scans, not just
    dry-runs.

    Now: the helper is a context manager that yields after the cap check.
    The caller's `with` block holds the slot through both dry-run AND the
    subsequent `analytics.execute(...)` until the body exits.

    Issue #171 fix: dry-run runs ONCE on the user's actual SQL (translated
    to BQ-native via `_rewrite_user_sql_for_bq_dry_run`). Pre-fix the
    pre-check did N dry-runs of synthetic ``SELECT * FROM <table>`` per
    referenced table — which ignored WHERE filters, column projection, and
    partition pruning, over-estimating scan size up to ~30,000× on
    partitioned/clustered tables and rejecting narrow queries that BQ
    itself would dry-run as a few MB.

    Issue #201 fix: when BQ rejects the rewritten SQL with a parse-level
    ``bq_bad_request`` (e.g. DuckDB-only syntax like ``::INT`` casts, or
    a rewriter bug that broke valid BQ-native input), retry with the
    user's ORIGINAL SQL — BQ-native input dry-runs cleanly. If the
    original ALSO fails, return a structured `remote_estimate_failed`
    HTTP 400 instead of the pre-#201 synthetic ``SELECT *`` per-table
    over-estimate. The synthetic fallback threw away user filters and
    routinely ballooned to "full table size", blocking legitimate narrow
    queries via `remote_scan_too_large`. Forbidden / upstream errors
    still propagate as HTTP 502.

    On retry-failure the surfaced `underlying` is the FIRST exception's
    message (the rewritten-SQL diagnostic) — not the second's. For the
    common case where the user references a catalog id (no qualifying
    dataset in their SQL), the second attempt is guaranteed to fail
    with the unhelpful ``Table "<id>" must be qualified with a dataset``,
    masking the actually-useful ``Unrecognized name: <column>`` /
    ``Syntax error`` diagnostic from the rewritten attempt. The
    second-attempt message is preserved as `underlying_original` for
    operator visibility.

    `user` (the full dict, distinct from `user_id`) is threaded through only
    to label the dry-run BQ jobs via `job_labels_for(user, "query")` — the
    quota/cap logic itself keys exclusively on `user_id`.

    Flow:
    1. `check_daily_budget` — over-cap users get 429 BEFORE any BQ work.
    2. `quota.acquire(user_id)` opened — concurrent-slot held throughout.
    3. Single dry-run of rewritten user SQL → `total_bytes`.
       On parse error, retry with the user's original SQL.
       On second parse error, raise 400 `remote_estimate_failed`.
    4. If total > cap → 400 `remote_scan_too_large`.
    5. Yield. Caller runs `analytics.execute(...)` + `record_bytes(...)`.
    6. On exit, slot released.

    Mutates `dry_run_set` in place: the third tuple element (bytes) is
    populated so the caller can sum and record bytes against the user's
    quota post-flight. Pin `total_bytes` on entry 0 and zero on the rest
    — BQ doesn't expose per-table bytes for a composite query — so
    `sum(b for _, _, b in dry_run_set)` still equals `total_bytes`.
    """
    quota = _build_quota_tracker()
    if user_bq is None:
        _check_daily_budget_http(quota, user_id)

    if user_bq is not None:
        try:
            with quota.acquire(user_id):
                yield None
        except QuotaExceededError as exc:
            raise _concurrent_slot_http(exc) from exc
        return

    _assert_googlesql_reading_agrees(sql)

    try:
        bq = get_bq_access()
    except BqAccessError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "kind": exc.kind,
                "message": exc.message,
                **(exc.details or {}),
            },
        ) from exc

    cap_bytes = _default_remote_query_cap_bytes()

    # `quota.acquire(user_id)` raises QuotaExceededError(KIND_CONCURRENT)
    # via __enter__ when the per-user concurrent-scan slot is at cap.
    # Catch around the `with` and map to HTTP 429 with the typed detail
    # shape — same shape as the daily-budget rejection above. Without
    # this, the exception propagates through @contextlib.contextmanager
    # and is caught by execute_query's generic `except Exception` →
    # returns HTTP 400 with a flattened "Query error: concurrent_scans:
    # N/M" string, dropping the typed retry_after_seconds field.
    # Devin Review #2 on PR #168.
    try:
        with quota.acquire(user_id):
            project = bq.projects.data
            rewritten_sql = _rewrite_user_sql_for_bq_dry_run(
                sql,
                name_lookups,
                project,
            )

            # Try the single-dry-run path first (issue #171). On BQ parse
            # errors (`bq_bad_request` — typically DuckDB-only syntax the
            # rewriter couldn't translate, OR — pre-#201 fix — a
            # rewriter-corrupted backtick path) retry the user's ORIGINAL
            # SQL: when the user submitted BQ-native SQL, the rewriter is
            # the only thing standing between them and a clean dry-run.
            # If the original ALSO fails, this is true DuckDB-only syntax
            # that BQ cannot estimate — fail fast with a structured
            # `remote_estimate_failed` instead of the pre-#201 synthetic
            # `SELECT *` over-estimate (which threw away user filters and
            # often ballooned to "full table size", blocking legitimate
            # narrow queries via `remote_scan_too_large`).
            #
            # All other BQ errors (forbidden, upstream) propagate as 502.
            total_bytes = 0
            try:
                total_bytes = _bq_dry_run_bytes(bq, rewritten_sql, user=user, agent_name="query")
            except BqAccessError as exc:
                if exc.kind != "bq_bad_request":
                    raise HTTPException(
                        status_code=502,
                        detail={
                            "kind": exc.kind,
                            "message": exc.message,
                            **(exc.details or {}),
                        },
                    ) from exc
                # Log the rejected SQL itself. Dry-run BQ jobs are not
                # retained by BigQuery, so once the request is over this
                # WARNING is the ONLY surviving evidence of what BQ was
                # actually asked to parse. Without it, triage cannot
                # distinguish a rewriter bug from user-side dialect drift —
                # an ambiguity that has cost a full investigation before.
                # Truncated: see `_sql_log_preview`.
                logger.warning(
                    "BQ dry-run rejected the rewritten SQL "
                    "(kind=%s, message=%s). Retrying with the user's "
                    "original SQL. rewritten_sql_preview=%r",
                    exc.kind,
                    exc.message,
                    _sql_log_preview(rewritten_sql, around=_bq_error_offset(exc.message, rewritten_sql)),
                )
                try:
                    total_bytes = _bq_dry_run_bytes(bq, sql, user=user, agent_name="query")
                except BqAccessError as exc2:
                    if exc2.kind != "bq_bad_request":
                        raise HTTPException(
                            status_code=502,
                            detail={
                                "kind": exc2.kind,
                                "message": exc2.message,
                                **(exc2.details or {}),
                            },
                        ) from exc2
                    raise HTTPException(
                        status_code=400,
                        detail={
                            "kind": "remote_estimate_failed",
                            "message": ("BigQuery rejected this query during cost estimation."),
                            # Branch the hint on the actual BQ error class —
                            # syntax errors (e.g. reserved-keyword aliases like
                            # `AS rows`) deserve a different pointer than
                            # column-not-found, which deserves a different one
                            # than table-not-found. Pre-#NNN this was a single
                            # hardcoded "column referenced doesn't exist" hint
                            # that misled analysts whenever BQ actually rejected
                            # on syntax. The first attempt's diagnostic
                            # (rewritten SQL — has the real BQ position info)
                            # is the more informative one to dispatch on.
                            "hint": _hint_for_bq_bad_request(exc.message),
                            # Surface the FIRST attempt's diagnostic (rewritten
                            # SQL — has the real "Unrecognized name" / syntax
                            # info). Second attempt for catalog-id-only SQL
                            # always fails with the unhelpful "must be
                            # qualified" message, so we keep it as
                            # `underlying_original` for operator context but
                            # don't lead with it.
                            "underlying": exc.message,
                            "underlying_original": exc2.message,
                        },
                    ) from exc2

            # Distribute the total to dry_run_set so the caller's
            # `record_bytes(sum(...))` stays correct. Per-table breakdown
            # is unavailable from a composite dry-run; pin total to entry
            # 0, zero the rest. (Same accounting symmetry whether the
            # bytes came from the rewritten SQL or the original-SQL
            # retry.)
            if dry_run_set:
                b0, t0, _ = dry_run_set[0]
                dry_run_set[0] = (b0, t0, total_bytes)
                for i in range(1, len(dry_run_set)):
                    bi, ti, _ = dry_run_set[i]
                    dry_run_set[i] = (bi, ti, 0)

            if enforce_cap and cap_bytes > 0 and total_bytes > cap_bytes:
                tables = [f"{b}.{t}" for b, t, _ in dry_run_set]
                view_targets = _view_targets_in(dry_run_set)
                suggestion = _scan_cap_suggestion(view_targets)
                raise HTTPException(
                    status_code=400,
                    detail={
                        "reason": "remote_scan_too_large",
                        "scan_bytes": total_bytes,
                        "limit_bytes": cap_bytes,
                        "tables": tables,
                        "view_targets": view_targets,
                        "suggestion": suggestion,
                    },
                )

            # Yield control to the handler — slot stays acquired while the
            # caller runs analytics.execute() + record_bytes().
            yield total_bytes
    except QuotaExceededError as exc:
        # Only KIND_CONCURRENT can land here (daily-budget already mapped
        # above; record_bytes never raises). Map to 429 with structured
        # detail consistent with the daily-budget shape.
        raise _concurrent_slot_http(exc) from exc


def _check_daily_budget_http(quota, user_id: str) -> None:
    try:
        quota.check_daily_budget(user_id)
    except QuotaExceededError as exc:
        raise HTTPException(
            status_code=429,
            detail={
                "reason": "daily_byte_cap_exceeded",
                "kind": exc.kind,
                "current": exc.current,
                "limit": exc.limit,
                "retry_after_seconds": exc.retry_after_seconds,
            },
        ) from exc


def _quota_exceeded_http(exc: QuotaExceededError) -> HTTPException:
    if exc.kind == KIND_DAILY_BYTES:
        return HTTPException(
            status_code=429,
            detail={
                "reason": "daily_byte_cap_exceeded",
                "kind": exc.kind,
                "current": exc.current,
                "limit": exc.limit,
                "retry_after_seconds": exc.retry_after_seconds,
            },
        )
    return _concurrent_slot_http(exc)


def _attach_backed_engine(sql: str, references) -> str | None:
    from src.remote_engines import get_engine
    from src.repositories import table_registry_repo

    masked = _mask_comments_for_path_scan(sql)
    if SF_PATH.search(masked):
        return "snowflake"
    if KBC_PATH.search(masked):
        return "keboola"
    try:
        rows = table_registry_repo().list_all()
    except Exception:
        return None
    for row in rows:
        source_type = str(row.get("source_type") or "")
        if (row.get("query_mode") or "") != "remote" or not source_type or get_engine(source_type) is not None:
            continue
        name = str(row.get("name") or "").lower()
        if name and references(name):
            return source_type
    return None


def _concurrent_slot_http(exc: QuotaExceededError) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail={
            "reason": "concurrent_slot_exceeded",
            "kind": exc.kind,
            "current": exc.current,
            "limit": exc.limit,
            "retry_after_seconds": exc.retry_after_seconds,
        },
    )


def _snapshot_sql_prelude(sql: str | None) -> tuple[str, str]:
    sql_lower = (sql or "").strip().lower()
    _extra_deny("select_only", sql_lower, lambda: _assert_select_only(sql_lower))

    sql = _strip_trailing_semicolon_outside_comments(sql or "")
    sql_lower = sql.strip().lower()

    if find_internal_refs(sql):
        raise HTTPException(
            status_code=400,
            detail="Internal tables cannot be snapshotted via --from-query.",
        )
    return sql, sql_lower


def run_remote_select_to_arrow(
    conn,
    user,
    sql,
    bq,
    quota,
    *,
    policy_info: dict | None = None,
    estimate_only: bool = False,
    consume: Callable[[Any], Any] | None = None,
):
    """Materialize a raw SELECT against a remote engine into an Arrow table (#616).

    Databricks statements branch out early to ``_materialize_databricks_select``
    and never reach the BigQuery machinery below; everything from the SELECT-only
    guard and the policy rewrite upward is shared.

    Backs the snapshot ``from_query`` mode used by ``agnes query --remote
    --auto-snapshot``: the analyst has explicitly opted into materializing a
    snapshot, so this path reuses the SAME validation as ``/api/query`` —
    SELECT-only guard, per-user view RBAC, BQ registry-gating, and the
    ``bigquery_query()`` rewrite for predicate pushdown — but deliberately
    does NOT apply the ``remote_scan_too_large`` cap (the cap is exactly what
    the analyst is bypassing). Daily-byte budget and concurrent-slot quotas
    still apply via ``quota``.

    When the rewrite fully pushes the query to BQ, the billable job runs via
    ``connectors.bigquery.access.run_bq_query_to_arrow`` (labeled
    ``client.query``) rather than the unlabeled DuckDB ``bigquery_query()``
    extension, so the job carries per-user cost-attribution labels (#752). The
    result is fully materialized either way, so this is shape-equivalent. Queries
    that can't be pushed (cross-source joins, DuckDB-only syntax) fall back to
    the extension path unlabeled.

    ``policy_info`` (Task 11, §10): an optional caller-supplied dict, mutated
    in place with ``{"policied_table_ids": [...]}`` when this SELECT touched
    an access-policied table -- the disclosure counterpart of ``job_info`` in
    ``app/api/v2_scan.py``'s ``_run_bq_scan``. This function returns a bare
    ``pyarrow.Table`` with no envelope of its own to carry the field, so
    ``/api/v2/scan``'s ``from_query`` branch passes a dict here to build the
    ``X-Agnes-Row-Scope`` response header. Callers that don't care leave it
    ``None`` and see no behavior change.

    Returns a ``pyarrow.Table`` of the FULL result. Raises:
        HTTPException — on RBAC / registry / SELECT-only rejection (same
            shapes as /api/query), surfaced by the v2_scan endpoint.
        QuotaExceededError — daily-budget / concurrent-slot exhaustion.
    """
    _assert_sql_within_length_cap(sql)
    sql, _ = _rewrite_registered_bq_paths(user, sql, conn)
    allowed = _allowed_tables_for_gates(user, conn)
    analytics = get_analytics_db_readonly()
    try:
        bq_routing = _plan_bq_routing(sql or "", conn)
        local_gate = _run_sql_gate(
            sql or "", analytics=analytics, user=user, sys_conn=conn, allowed=allowed, routing=bq_routing
        )
        sql, sql_lower = _snapshot_sql_prelude(sql)

        # Same non-admin SQL RBAC as /api/query (catalog gate #868 + view-name
        # denylist + internal-extract denylist M1), shared via the helper.
        references = local_gate.reference_test(sql_lower)
        _enforce_non_admin_sql_rbac(analytics, sql_lower, allowed, references, user)
        _refuse_materialized_bigquery_reference(sql_lower, user, references)

        # Table access policies (§5/§6) — same substitution as /api/query's
        # execute_query, shared here so a snapshot materialize can't be used
        # to bypass a policy /api/query would have enforced. See that
        # handler's comment for the full rationale; error→HTTP mapping
        # mirrors it exactly.
        try:
            policy_rewritten_sql, policy_params, policied_table_ids = rewrite_sql(
                sql,
                user,
                dialect=_policy_parse_dialect(sql, sql_lower),
                fallback_dialect="bigquery" if bq_routing.pushes_down else None,
            )
        except PolicyNameCollision as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "reason": "policy_name_collision",
                    "table": exc.table_id,
                    "fix": "rename your CTE",
                },
            ) from exc
        except PolicyIdentityUnresolvable as identity_exc:
            raise HTTPException(status_code=403, detail=identity_exc.detail()) from identity_exc
        except PolicyError as exc:
            _raise_user_sql_policy_error(exc, sql, conn, user, allowed)

        # S3 (RLS review, #1979; extended here for #2147): the same
        # empty/never-synced `policy_mapping` guard `execute_query` applies,
        # placed the same way -- right after `policied_table_ids` is known
        # and before any engine executes anything -- so a `--from-query`
        # snapshot can't bypass a check `/api/query` itself would have
        # enforced on the identical SQL.
        _assert_no_empty_policy_mapping(policied_table_ids)

        # Which engine materializes this snapshot. Both registered remote
        # engines can; anything else is refused up front with the command that
        # does work, rather than skipping the BQ-only registry gate below and
        # then failing deep inside DuckDB with "table does not exist" (a
        # `query_mode='remote'` row has no local view on any engine).
        from src.remote_engines import CrossEngineError, referenced_remote_rows, resolve_single_engine

        try:
            _engine = resolve_single_engine(referenced_remote_rows(sql, sql_lower))
        except CrossEngineError as exc:
            raise HTTPException(status_code=400, detail=exc.detail()) from exc
        if _engine == "databricks":
            if not bq_routing.databricks:
                local_gate.enforce()
            _dbx_table = _materialize_databricks_select(
                sql,
                sql_lower,
                conn,
                user,
                allowed,
                quota=quota,
                policied_table_ids=policied_table_ids,
                policy_info=policy_info,
                estimate_only=estimate_only,
            )
            # `None` means the planner declined because the experimental Unity
            # Catalog ATTACH gave DuckDB a local view for every referenced row.
            # That is an ordinary local query — fall through, don't return an
            # empty result. Clearing `_engine` is what actually makes it fall
            # through: leaving it set to "databricks" walked straight into the
            # unsupported-engine refusal below, so the ATTACH path — the one
            # case this branch exists to let through — was rejected.
            if _dbx_table is not None:
                return consume(_dbx_table) if consume is not None else _dbx_table
            local_gate.enforce()
            _engine = None
        if _engine is not None and _engine != "bigquery":
            raise HTTPException(
                status_code=400,
                detail={
                    "reason": "snapshot_engine_unsupported",
                    "engine": _engine,
                    "message": (
                        f"Snapshots can only be materialized from BigQuery or Databricks; this query runs on {_engine}."
                    ),
                    "hint": (
                        "Run it with `agnes query --remote` for an interactive answer, or register "
                        "it as a query_mode='materialized' table so the scheduler syncs it."
                    ),
                },
            )

        _bq_referenced: list = []
        dry_run_set, name_lookups, blocked_bq_path = _bq_guardrail_inputs(
            sql,
            sql_lower,
            conn,
            user,
            allowed,
            referenced=_bq_referenced,
        )
        if blocked_bq_path is not None:
            _refuse_blocked_bq_path(user, sql, conn, blocked_bq_path)

        # Snowflake direct-path guard — the same gate `/api/query` applies, for
        # the same reason. `src/db.py` re-ATTACHes the `sf` catalog on the
        # read-only analytics connection this path executes against, and
        # `_local_extract_catalogs` deliberately excludes non-`duckdb` catalogs
        # from the #868 catalog gate, so without this an `sf."schema"."table"`
        # reference reaches Snowflake with no registration and no grant check.
        # `resolve_single_engine` above does not know Snowflake either, so it
        # does not refuse the statement on this path.
        blocked_sf_path = _sf_guardrail_inputs(sql, sql_lower, conn, user, allowed)
        if blocked_sf_path is not None:
            _extra_deny("sf_paths", sql_lower, functools.partial(_raise_forbidden, blocked_sf_path))

        # Keboola direct-path guard (#1492) — the `kbc` catalog is re-ATTACHed
        # on the same read-only analytics connection, for the same reason as
        # `sf` above, and `resolve_single_engine` does not know Keboola either.
        blocked_kbc_path = _kbc_guardrail_inputs(sql, sql_lower, conn, user, allowed)
        if blocked_kbc_path is not None:
            _extra_deny("kbc_paths", sql_lower, functools.partial(_raise_forbidden, blocked_kbc_path))

        # See _identity_for_audit — a restricted principal has no ".get".
        user_id = _quota_key(user)
        if dry_run_set or _engine == "bigquery":
            _bq_rows = _bigquery_rows_in(_bq_referenced) or referenced_remote_rows(sql, sql_lower).get("bigquery", [])
            refuse_local_copy_in_passthrough(user, _bq_rows)
            _assert_service_catalog_names(user, sql, conn)
        if estimate_only:
            return _estimate_remote_select(
                sql,
                user,
                bq,
                conn,
                allowed,
                engine=_engine,
                dry_run_set=dry_run_set,
                name_lookups=name_lookups,
                policied_table_ids=policied_table_ids,
                bq_routing=bq_routing,
                attach_engine=_attach_backed_engine(sql, references),
            )
        quota.check_daily_budget(user=user_id)
        with bq_references.statement_scope(), quota.acquire(user=user_id):
            # Dry-run the rewritten SQL purely to bill the user's daily byte
            # quota — NO cap enforcement here (that's the whole point of the
            # opt-in). Fail closed: without an estimate we cannot bill the
            # daily byte budget, and proceeding at 0 cost would let an analyst
            # bypass the budget via --auto-snapshot during a BQ dry-run outage.
            # Mirror /api/query's `remote_estimate_failed` behavior.
            total_bq_bytes = 0
            if dry_run_set:
                _assert_googlesql_reading_agrees(sql)
                try:
                    project = bq.projects.data
                    rewritten = _rewrite_user_sql_for_bq_dry_run(
                        sql,
                        name_lookups,
                        project,
                    )
                    total_bq_bytes = _bq_dry_run_bytes(bq, rewritten, user=user, agent_name="query")
                except HTTPException:
                    raise
                except Exception as exc:
                    raise HTTPException(
                        status_code=400,
                        detail={
                            "reason": "remote_estimate_failed",
                            "message": (
                                "BigQuery dry-run estimate failed; the scan "
                                "cannot be billed against your daily budget, "
                                "so the materialize is refused. Retry shortly."
                            ),
                        },
                    ) from exc

            # Plans the push-down against the ORIGINAL `sql`, not
            # `policy_rewritten_sql`. Fine when no table this query
            # touches is policied (the common case) — when
            # `policied_table_ids` is non-empty, `inner_sql`/`execution_sql`
            # below are NEVER used to execute anything; see the branch
            # immediately below (mirrors execute_query's identically
            # structured branch, §7.1-§7.4).
            execution_sql, did_rewrite, billing_project, inner_sql = bq_routing.execution_plan()

            if did_rewrite and policied_table_ids:
                # §7.1-§7.4: see execute_query's identically commented
                # branch — this query touches a policied
                # `query_mode='remote'` table and is otherwise
                # push-down-eligible, so it runs directly against the BQ
                # jobs API with the policy transpiled + bound as named
                # parameters, never through the unlabeled `bigquery_query()`
                # extension and never falling back to an unfiltered
                # execution on failure. No outer LIMIT here — a snapshot
                # materialize wants the full, uncapped result.
                try:
                    table = _execute_policied_remote_bq(
                        sql,
                        user,
                        bq,
                        name_lookups=name_lookups,
                        labels=job_labels_for(user, "query"),
                        expected_ids=policied_table_ids,
                        consume=consume,
                    )
                except PolicyNameCollision as exc:
                    raise HTTPException(
                        status_code=400,
                        detail={
                            "reason": "policy_name_collision",
                            "table": exc.table_id,
                            "fix": "rename your CTE",
                        },
                    ) from exc
                except PolicyIdentityUnresolvable as identity_exc:
                    raise HTTPException(status_code=403, detail=identity_exc.detail()) from identity_exc
                except PolicyError as exc:
                    _raise_user_sql_policy_error(exc, sql, conn, user, allowed)
            else:
                if not (did_rewrite and inner_sql is not None):
                    local_gate.enforce()
                    # Non-push-down (ATTACH-catalog) path: run the
                    # access-policy-rewritten SQL instead of the raw analyst
                    # SQL. Byte-identical to `execution_sql` here (a no-op)
                    # unless a table this query touches is policied.
                    execution_sql = policy_rewritten_sql
                if policied_table_ids:
                    # Read-path guard (§17) — the same fail-closed check
                    # `execute_query`'s identically structured branch runs,
                    # and it matters MORE here: this result is written
                    # straight to the analyst's snapshot parquet, so a
                    # masking policy that re-derives a column while `*`
                    # still emits the original persists BOTH copies to
                    # disk, past every live enforcement point. Arrow, unlike
                    # the JSON row surfaces, happily carries two fields of
                    # the same name. `probe_policy` rejects such a policy at
                    # save time, but only once the base table has a
                    # resolvable schema — a policy attached before the table
                    # synced slips through, which is exactly the gap this
                    # closes. Not needed on the push-down branch above:
                    # BigQuery itself refuses a result with duplicate output
                    # column names.
                    try:
                        assert_policied_reads_unique(analytics, policied_table_ids, user)
                    except PolicyError as exc:
                        _raise_user_sql_policy_error(exc, sql, conn, user, allowed)
                if did_rewrite and inner_sql is not None:
                    bq_references.assert_service_statement(user, bq, inner_sql, labels=job_labels_for(user, "query"))
                else:
                    _assert_service_bigquery_rows(user, _bigquery_rows_in(_bq_referenced), bq)
                try:
                    try:
                        if did_rewrite and inner_sql is not None:
                            # #752: this path fully materializes the result to Arrow
                            # anyway, so run the billable job through
                            # google-cloud-bigquery `client.query(labels=...)` (like
                            # /api/v2/scan) instead of the unlabeled DuckDB
                            # `bigquery_query()` extension. The job then carries
                            # cost-attribution labels for the requesting user. The
                            # BQ-native `inner_sql` is what the extension would have
                            # sent to `jobs.query`. The bq client bills under
                            # `bq.projects.billing` (quota_project_id), matching the
                            # billing_project the extension path passes as
                            # bigquery_query()'s first arg.
                            table, _job_info = (run_bq_query_to_arrow_stream if consume else run_bq_query_to_arrow)(
                                bq,
                                inner_sql,
                                labels=job_labels_for(user, "query"),
                            )
                        elif policy_params:
                            table = analytics.execute(execution_sql, policy_params).arrow()
                        else:
                            table = analytics.execute(execution_sql).arrow()
                    except HTTPException:
                        raise
                    except Exception as exc:
                        # A rewritten query rejected by BQ (DuckDB-only syntax that
                        # survived identifier rewrite) falls back to the original SQL
                        # via the ATTACH-catalog extension path — slower but correct.
                        # This fallback job is unlabeled (extension-owned), matching
                        # the interactive /api/query fallback contract. Retries on
                        # the policy-rewritten SQL, not the raw `sql` — this
                        # fallback re-enters the ATTACH-catalog path, so it must
                        # stay policy-filtered too. Reachable ONLY when NOT
                        # (did_rewrite and policied_table_ids) — see the branch
                        # above — so this never re-exposes the unfiltered
                        # original (§7.4).
                        if did_rewrite and _looks_like_bq_rewrite_parse_error(exc):
                            local_gate.enforce()
                            if policy_params:
                                table = analytics.execute(policy_rewritten_sql, policy_params).arrow()
                            else:
                                table = analytics.execute(policy_rewritten_sql).arrow()
                        else:
                            raise
                    if consume is not None:
                        table = consume(table)
                except HTTPException:
                    # Don't re-wrap structured rejections raised below (RBAC,
                    # SELECT-only, registry) — let them propagate.
                    raise
                except SpoolStorageError:
                    raise
                except BqAccessError:
                    # #752: the labeled client.query path raises BqAccessError with
                    # a kind (auth_failed / bq_forbidden / bq_bad_request / …). Let
                    # it propagate so scan_endpoint maps it to the right HTTP status
                    # (500 / 502 / 400) instead of flattening every BQ failure into
                    # a generic 400 duckdb_execution_error.
                    raise
                except Exception as exc:
                    # Map DuckDB execution errors (syntax error, missing table,
                    # type mismatch) to a structured 400 mirroring the normal
                    # /api/query path (`app/api/query.py` ~line 714) so the
                    # scan_endpoint caller surfaces a user-friendly error
                    # instead of a raw 500. Devin Review ANALYSIS_0003 on #620.
                    raise HTTPException(
                        status_code=400,
                        detail={
                            "reason": "duckdb_execution_error",
                            "message": _query_error_for_caller(str(exc), allowed),
                        },
                    ) from exc

            if dry_run_set and total_bq_bytes:
                try:
                    quota.record_bytes(user=user_id, n=total_bq_bytes)
                except Exception:
                    logger.warning("quota record_bytes failed for user=%s", user_id)
        # Task 11 (§10): this function's plain pyarrow.Table return has no
        # envelope of its own to carry policied_table_ids (from the
        # rewrite_sql call above) — report it through policy_info instead,
        # so /api/v2/scan's from_query branch can build the
        # X-Agnes-Row-Scope header.
        if policy_info is not None:
            policy_info["policied_table_ids"] = list(policied_table_ids)
        return table
    finally:
        analytics.close()
