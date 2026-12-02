"""RemoteQueryEngine — two-phase BQ registration + DuckDB execution.

Phase 1 (register_bq): validate SQL, COUNT(*) pre-check against BigQuery,
fetch Arrow table, check memory, register as DuckDB view.

Phase 2 (execute): validate SQL, execute against DuckDB (which may reference
registered BQ views), serialize and return results.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

import duckdb

from src.result_rows import cursor_rows
from src.source_access.refusals import SourceAccessRefusal
from src.sql_masking import find_sql_keyword
from src.sql_safe import SQL_INTROSPECTION_RE

if TYPE_CHECKING:
    from connectors.bigquery.access import BqAccess

_SAFE_IDENTIFIER = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")

_RESERVED_ALIASES = {
    "information_schema",
    "duckdb_tables",
    "duckdb_columns",
    "duckdb_databases",
    "duckdb_settings",
    "duckdb_functions",
    "duckdb_views",
    "duckdb_indexes",
    "duckdb_schemas",
    "main",
    "memory",
    "system",
    "temp",
}

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# SQL blocklist — based on app/api/query.py, extended with additional DuckDB metadata tables
# ---------------------------------------------------------------------------

_BLOCKED_KEYWORDS: list[str] = [
    # File access functions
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
    "glob(",
    "list_files",
    "'/",
    '"/',
    "http://",
    "https://",
    "s3://",
    "gcs://",
    # DuckDB metadata (leaks schema info regardless of RBAC)
    "information_schema",
    "duckdb_tables",
    "duckdb_columns",
    "duckdb_databases",
    "duckdb_settings",
    "duckdb_functions",
    "duckdb_views",
    "duckdb_indexes",
    "duckdb_schemas",
    # SQLite-compat catalog views — `SELECT sql FROM sqlite_master` returns
    # every view's CREATE VIEW body, disclosing the absolute parquet paths the
    # orchestrator bakes into master views (`read_parquet('/data/extracts/…')`).
    # This engine executes against a local DuckDB connection that may carry
    # those views (the hybrid BQ+local join path), so the leak applies here too.
    # Kept in lockstep with app/api/query.py's `_BLOCKED_SQL_TOKENS`.
    "sqlite_master",
    "sqlite_schema",
    "sqlite_temp_master",
    "sqlite_temp_schema",
    # Leaks cached external file paths (absolute parquet paths) directly.
    "duckdb_external_file_cache",
    "pragma_table_info",
    "pragma_storage_info",
    # Relative path traversal
    "'../",
    '"../',
    # Multiple statements
    ";",
]


# ---------------------------------------------------------------------------
# Exception
# ---------------------------------------------------------------------------


class RemoteQueryError(Exception):
    """Raised by RemoteQueryEngine for all controlled error conditions.

    Attributes:
        error_type: One of "row_limit", "memory_limit", "bq_error",
                    "query_error", "timeout".
        details: Optional dict with additional context.
    """

    def __init__(
        self,
        message: str,
        error_type: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.details = details or {}


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


def _strip_leading_sql_comments(sql: str, *, hash_comments: bool = False) -> str:
    """Return *sql* with leading SQL comments removed so a ``^(select|with)``
    check sees the first real statement keyword.

    Strips any stack of leading ``--`` line comments and ``/* … */`` block
    comments (plus surrounding whitespace). DuckDB and BigQuery both tolerate
    leading comments, so this lets the SELECT/WITH guard agree with them and
    with the local ``agnes query`` path. Used ONLY for the starts-with-a-keyword
    check — callers keep scanning the original SQL with the blocklist, so a
    comment can never be used to smuggle a blocked keyword through.

    ``hash_comments`` also strips a leading ``#`` line comment — BigQuery's
    third comment style, which DuckDB does NOT recognize. Opt-in and unset by
    default so the DuckDB call sites (this module's own ``_validate_sql`` and
    ``app/api/query.py``) are unaffected; only the BigQuery call sites
    (``_validate_bq_sql``) pass ``hash_comments=True``.

    ``hash_comments`` also changes where a ``--`` line comment ends: BigQuery
    terminates a ``--`` or ``#`` line comment at a bare ``\\r`` as well as
    ``\\n`` (matching ``_mask_comments_bigquery``'s lexer), while DuckDB ends
    one at ``\\n`` only. Without this, a valid BigQuery query with a bare-CR
    header line comment is stripped down to the empty string and wrongly
    refused as not starting with SELECT/WITH.
    """
    s = sql
    while True:
        stripped = s.lstrip()
        if stripped.startswith("--") or (hash_comments and stripped.startswith("#")):
            # Line comment runs to the next newline (or end of string) —
            # or to a bare carriage return too, for BigQuery.
            if hash_comments:
                newline = next((i for i, ch in enumerate(stripped) if ch in "\r\n"), -1)
            else:
                newline = stripped.find("\n")
            s = "" if newline == -1 else stripped[newline + 1 :]
            continue
        if stripped.startswith("/*"):
            # Search for the closing */ AFTER the two-char opener, so a comment
            # like `/*/ …` doesn't match the opener's own `*` + the next `/` as
            # a spurious close (which would leave the real statement's guard
            # bypassed while DuckDB parses on to the true close).
            end = stripped.find("*/", 2)
            if end == -1:
                # Unterminated block comment — leave it so the guard rejects.
                return stripped
            s = stripped[end + 2 :]
            continue
        return stripped


_STATEMENT_SEPARATOR_TOKEN = ";"


def _mask_comments_duckdb(body: str, *, mask_literals: bool) -> str:
    """Comment (and optionally literal) masking for the DuckDB validation
    path, via ``app/api/query.py``'s own guard-accurate scanner — reused
    rather than growing a second copy of the literal/comment/nesting rules
    (the drift class this pair of blocklists exists to avoid); the import is
    function-local because ``app.api.query`` imports this module. It is the
    same direction of reuse as that module's import of
    ``_strip_leading_sql_comments`` from here. Kept in lockstep with
    ``app/api/query.py::_assert_select_only``.

    ``mask_literals`` — blank string literals too (in lockstep with
    ``_assert_select_only``) or merely step over them, leaving a `;` inside
    one visible and therefore still refused.

    Raises ``RemoteQueryError`` on an unterminated literal / identifier /
    comment: whatever follows the opener must never be silently treated as
    commented out.
    """
    from app.api.query import _AmbiguousSqlQuotingError, _scan_and_mask_sql, _UnterminatedSqlLiteralError

    try:
        return _scan_and_mask_sql(body, mask_comments=True, strict=True, mask_literals=mask_literals)
    except (_UnterminatedSqlLiteralError, _AmbiguousSqlQuotingError) as exc:
        raise RemoteQueryError(
            f"Malformed SQL: {exc}",
            error_type="query_error",
        ) from None


def _mask_for_keyword_scan_duckdb(body: str) -> str:
    from app.api.query import _AmbiguousSqlQuotingError, _scan_and_mask_sql, _UnterminatedSqlLiteralError

    try:
        return _scan_and_mask_sql(body, mask_comments=False, strict=True, mask_identifiers=True)
    except (_UnterminatedSqlLiteralError, _AmbiguousSqlQuotingError) as exc:
        raise RemoteQueryError(
            f"Malformed SQL: {exc}",
            error_type="query_error",
        ) from None


def _mask_comments_bigquery(body: str) -> str:
    """Comment masking for the BigQuery validation path, via the
    engine-accurate lexer (``src.sql_masking.mask_engine_sql``) rather than
    the DuckDB-shaped scanner above: BigQuery nests block comments
    differently (no nesting at all — DuckDB nests), has no backslash
    escapes in ordinary strings the way BigQuery does, and ends a ``--``/``#``
    comment at a bare ``\\r`` as well as ``\\n``. Reusing the DuckDB scanner
    here let three shapes of BigQuery SQL carry an ACTIVE `;` separator past
    the guard undetected — a security regression, not a formatting quirk.

    String literals stay VISIBLE (``mask_literals=False``): BigQuery's
    literal syntax is not DuckDB's, so a `;` inside a mis-read literal must
    never be able to HIDE a real terminator. Identifiers are left unmasked
    too — irrelevant to the `;` scan and this path never needed them masked.

    Raises ``RemoteQueryError`` on an unterminated literal / identifier /
    comment — fail closed, same contract as the DuckDB path.
    """
    from src.sql_masking import UnterminatedSqlLiteralError as _EngineUnterminatedSqlLiteralError
    from src.sql_masking import mask_engine_sql

    try:
        return mask_engine_sql(
            body, dialect="bigquery", mask_comments=True, mask_literals=False, mask_identifiers=False
        )
    except _EngineUnterminatedSqlLiteralError as exc:
        raise RemoteQueryError(
            f"Malformed SQL: {exc}",
            error_type="query_error",
        ) from None


def _mask_identifiers_bigquery(body: str) -> str:
    from src.sql_masking import UnterminatedSqlLiteralError as _EngineUnterminatedSqlLiteralError
    from src.sql_masking import mask_engine_sql

    try:
        return mask_engine_sql(
            body, dialect="bigquery", mask_comments=False, mask_literals=False, mask_identifiers=True
        )
    except _EngineUnterminatedSqlLiteralError as exc:
        raise RemoteQueryError(
            f"Malformed SQL: {exc}",
            error_type="query_error",
        ) from None


_SQL_STRING_FUNCTION_CALL = re.compile(
    r"""["`\[]?\b(?P<name>bigquery_query|bigquery_scan|bigquery_execute|bigquery_jobs|query_table|query)\b["`\]]?\s*\("""
)


def _validate_sql(sql: str) -> None:
    """Raise RemoteQueryError if *sql* contains blocked patterns.

    Raises:
        RemoteQueryError: with error_type="query_error" if validation fails.
    """
    from src.sql_masking import strip_trailing_statement_separator

    sql_lower = sql.strip().lower()
    # Tolerate exactly one trailing semicolon (see app/api/query.py's
    # _assert_select_only) rather than treating it as a second statement.
    # Stripped against a comments-masked copy — the LAST `;` in the raw text
    # can live inside a trailing comment (`select 1; -- note;`), and removing
    # that one instead would leave the real terminator in place.
    body = strip_trailing_statement_separator(sql_lower, _mask_comments_duckdb(sql_lower, mask_literals=True))

    from app.api.query import _BLOCKED_DML_DDL_KEYWORDS

    blocked_word = find_sql_keyword(_mask_for_keyword_scan_duckdb(body), _BLOCKED_DML_DDL_KEYWORDS)
    if blocked_word:
        raise RemoteQueryError(
            f"Blocked SQL pattern: {blocked_word!r}",
            error_type="query_error",
            details={"blocked_keyword": blocked_word},
        )
    for keyword in _BLOCKED_KEYWORDS:
        if keyword == _STATEMENT_SEPARATOR_TOKEN:
            # Checked below over a comments-masked copy instead — a `;` in a
            # comment is not a second statement. Kept in lockstep with
            # `app/api/query.py::_assert_select_only`.
            continue
        if keyword in body:
            raise RemoteQueryError(
                f"Blocked SQL pattern: {keyword!r}",
                error_type="query_error",
                details={"blocked_keyword": keyword},
            )
    blocked_call = _SQL_STRING_FUNCTION_CALL.search(_mask_comments_duckdb(body, mask_literals=True))
    if blocked_call:
        raise RemoteQueryError(
            f"Blocked SQL pattern: {blocked_call.group('name')!r}",
            error_type="query_error",
            details={"blocked_keyword": blocked_call.group("name")},
        )
    from app.api.query import (
        _CATALOG_METADATA_MESSAGE,
        _has_embedded_catalog_statement,
        _has_introspection_table_source,
        _mask_sql_for_guard,
    )

    if (
        SQL_INTROSPECTION_RE.search(_mask_sql_for_guard(body, mask_comments=False))
        or _has_introspection_table_source(body)
        or _has_embedded_catalog_statement(body)
    ):
        raise RemoteQueryError(_CATALOG_METADATA_MESSAGE, error_type="query_error")

    if _STATEMENT_SEPARATOR_TOKEN in body and _STATEMENT_SEPARATOR_TOKEN in _mask_comments_duckdb(
        body, mask_literals=True
    ):
        raise RemoteQueryError(
            f"Blocked SQL pattern: {_STATEMENT_SEPARATOR_TOKEN!r}",
            error_type="query_error",
            details={"blocked_keyword": _STATEMENT_SEPARATOR_TOKEN},
        )

    # The access-policy scalar UDFs (``agnes_hmac``) are registered on the
    # very analytics connection this engine executes against, so a caller
    # who could name them would compute the keyed pseudonym of any candidate
    # value and dictionary-match a masked column. Same reservation as
    # ``app/api/query.py::_assert_select_only`` -- kept on the shared name
    # set so the two guards cannot drift.
    from src.access_policy_udf import POLICY_UDF_NAMES

    for reserved in sorted(POLICY_UDF_NAMES):
        if reserved in body:
            raise RemoteQueryError(
                f"Reserved function {reserved!r} may only appear in an access policy body",
                error_type="query_error",
                details={"reserved_function": reserved, "reason": "policy_udf_reserved"},
            )

    import re as _re

    if not _re.match(r"^(select|with)\s", _strip_leading_sql_comments(body)):
        raise RemoteQueryError(
            "Query must start with SELECT or WITH",
            error_type="query_error",
        )


# BQ SQL blocklist — only blocks write/mutation operations
_BQ_BLOCKED_KEYWORDS = frozenset({"drop", "delete", "insert", "update", "alter", "create", "truncate", "merge"})


def _strip_bq_trailing_terminator(sql: str) -> str:
    """Blank exactly one trailing `;` from *sql*, per BigQuery's own lexical
    rules — the normalized form both ``_validate_bq_sql`` and
    ``RemoteQueryEngine.register_bq`` must agree on, so a statement accepted
    by validation embeds identically rather than dying on a leftover `;`
    inside the ``SELECT ... FROM (<body>) AS _q`` wrapper.
    """
    from src.sql_masking import strip_trailing_statement_separator

    return strip_trailing_statement_separator(sql, _mask_comments_bigquery(sql))


def _validate_bq_sql(sql: str) -> None:
    """Validate BQ SQL — narrower than DuckDB blocklist, only blocks writes."""
    sql_lower = sql.strip().lower()
    # Tolerate exactly one trailing semicolon (see app/api/query.py's
    # _assert_select_only) rather than treating it as a second statement.
    # Stripped against a BigQuery-lexed comment-masked copy — the LAST `;` in
    # the raw text can live inside a trailing comment (`select 1; # note;`),
    # and removing that one instead would leave the real terminator in place.
    body = _strip_bq_trailing_terminator(sql_lower)
    blocked_word = find_sql_keyword(_mask_identifiers_bigquery(body), _BQ_BLOCKED_KEYWORDS)
    if blocked_word:
        raise RemoteQueryError(
            f"Blocked BQ SQL keyword: {blocked_word}",
            error_type="query_error",
        )
    # `;` only: a terminator inside a comment is not a second statement. String
    # literals stay VISIBLE here (`mask_literals=False`, inside
    # `_mask_comments_bigquery`) — BigQuery's literal forms (triple-quoted,
    # raw strings) are not DuckDB's, so a `;` in one is still refused rather
    # than risk the masker mis-reading a span and hiding a real terminator.
    if _STATEMENT_SEPARATOR_TOKEN in body and _STATEMENT_SEPARATOR_TOKEN in _mask_comments_bigquery(body):
        raise RemoteQueryError(
            f"Blocked BQ SQL keyword: {_STATEMENT_SEPARATOR_TOKEN}",
            error_type="query_error",
        )
    import re as _re

    if not _re.match(r"^(select|with)\s", _strip_leading_sql_comments(body, hash_comments=True)):
        raise RemoteQueryError(
            "BQ query must start with SELECT or WITH",
            error_type="query_error",
        )


def load_config() -> dict[str, Any]:
    """Load the ``remote_query:`` section from instance.yaml.

    Returns an empty dict if the section is missing or config cannot be loaded.
    """
    try:
        from app.instance_config import get_value

        return get_value("remote_query", default={}) or {}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class RemoteQueryEngine:
    """Two-phase query engine: BQ registration (Phase 1) + DuckDB execution (Phase 2).

    Args:
        conn: Open DuckDB connection used for both view registration and querying.
        bq_access: Optional ``BqAccess`` instance for BigQuery access. When ``None``
            (the default), it is resolved lazily on first BQ call via
            ``connectors.bigquery.access.get_bq_access()``. Pure-DuckDB callers that
            never invoke ``register_bq`` can leave it ``None`` even in environments
            without BQ config.
        max_bq_registration_rows: Maximum rows allowed in a single BQ registration.
        max_memory_mb: Maximum in-memory Arrow table size (MiB).
        max_result_rows: Maximum rows returned by ``execute()``.
        timeout_seconds: Query timeout (reserved for future use).
    """

    def __init__(
        self,
        conn: duckdb.DuckDBPyConnection,
        *,
        bq_access: BqAccess | None = None,
        max_bq_registration_rows: int = 500_000,
        max_memory_mb: float = 2048.0,
        max_result_rows: int = 100_000,
        max_result_bytes: int = 0,
        timeout_seconds: int = 300,
    ) -> None:
        self._conn = conn
        self._bq = bq_access
        self.max_bq_registration_rows = max_bq_registration_rows
        self.max_memory_mb = max_memory_mb
        self.max_result_rows = max_result_rows
        self.max_result_bytes = max_result_bytes
        self.timeout_seconds = timeout_seconds

        # Track which aliases have been registered in this session
        self._registered: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Phase 1
    # ------------------------------------------------------------------

    def register_bq(
        self, alias: str, bq_sql: str, *, job_labels: dict[str, str] | None = None, principal: Any = None
    ) -> dict[str, Any]:
        """Register a BigQuery query result as a DuckDB view.

        Steps:
        1. Validate *bq_sql* against the SQL blocklist.
        2. COUNT(*) pre-check via BQ client.
        3. Execute the actual BQ query and fetch as Arrow table.
        4. Check in-memory size against *max_memory_mb*.
        5. Register Arrow table in DuckDB under *alias*.

        Args:
            alias: DuckDB view name to register (e.g. ``"bq_orders"``).
            bq_sql: SQL query to execute on BigQuery.
            job_labels: Optional BQ job labels for cost attribution.

        Returns:
            ``{alias, rows, columns, memory_mb}``

        Raises:
            RemoteQueryError: For row/memory limits or BQ errors.
            ImportError: If google-cloud-bigquery is not installed.
        """
        if not _SAFE_IDENTIFIER.match(alias or ""):
            raise RemoteQueryError(
                f"Invalid alias {alias!r}: must be a valid SQL identifier",
                error_type="query_error",
            )
        if alias.lower() in _RESERVED_ALIASES:
            raise RemoteQueryError(
                f"Reserved alias {alias!r}: cannot shadow system objects",
                error_type="query_error",
            )

        _validate_bq_sql(bq_sql)

        # The guard above tolerates one trailing semicolon; strip it here —
        # via the SAME BigQuery-lexed normalization the guard just accepted —
        # so neither the COUNT(*) pre-check subquery wrap below nor the data
        # fetch sees an embedded ";" (legal at top level, a parse error once
        # wrapped). Using the naive "strip the last ';' in the raw text"
        # instead would pick one INSIDE a trailing comment when the guard's
        # own (correct) normalization picked the real terminator, embedding a
        # statement the validator never actually saw.
        bq_sql = _strip_bq_trailing_terminator(bq_sql)

        client = self._get_bq_client()

        from src.source_access.bq_references import assert_service_statement

        assert_service_statement(principal, self._bq, bq_sql, labels=job_labels, refuse_information_schema=True)

        # Tag the BQ jobs for per-user/workload cost attribution.
        from google.cloud import bigquery

        job_config = bigquery.QueryJobConfig(labels=job_labels) if job_labels else None

        # --- Phase 1a: COUNT(*) pre-check ---
        # `terminate_subquery_body` guards against a trailing line comment
        # (e.g. `-- generated;`, left by `_strip_bq_trailing_terminator`)
        # swallowing the wrapper's own closing paren.
        from src.sql_masking import terminate_subquery_body

        count_sql = f"SELECT COUNT(*) FROM ({terminate_subquery_body(bq_sql)}) AS _cnt"
        try:
            count_job = client.query(count_sql, job_config=job_config)
            count_arrow = count_job.to_arrow()
            count_value = int(count_arrow.column(0)[0].as_py())
        except RemoteQueryError:
            raise
        except Exception as exc:
            raise RemoteQueryError(
                f"BQ COUNT pre-check failed: {exc}",
                error_type="bq_error",
                details={"original_error": str(exc)},
            ) from exc

        if count_value > self.max_bq_registration_rows:
            raise RemoteQueryError(
                f"BQ result has {count_value:,} rows, exceeding the limit of {self.max_bq_registration_rows:,}.",
                error_type="row_limit",
                details={
                    "count": count_value,
                    "max": self.max_bq_registration_rows,
                },
            )

        # --- Phase 1b: Fetch actual data ---
        try:
            data_job = client.query(bq_sql, job_config=job_config)
            try:
                arrow_table = data_job.to_arrow()
            except Exception as storage_exc:
                if "readsessions" in str(storage_exc) or "PERMISSION_DENIED" in str(storage_exc):
                    logger.warning("BQ Storage API unavailable, falling back to REST")
                    arrow_table = data_job.to_arrow(create_bqstorage_client=False)
                else:
                    raise
        except RemoteQueryError:
            raise
        except Exception as exc:
            raise RemoteQueryError(
                f"BQ query failed: {exc}",
                error_type="bq_error",
                details={"original_error": str(exc)},
            ) from exc

        # --- Phase 1c: Memory check (accurate, post-fetch) ---
        memory_mb = arrow_table.nbytes / (1024 * 1024)
        if memory_mb > self.max_memory_mb:
            raise RemoteQueryError(
                f"Arrow table uses {memory_mb:.1f} MiB, exceeding the limit of {self.max_memory_mb:.1f} MiB.",
                error_type="memory_limit",
                details={"memory_mb": memory_mb, "max_memory_mb": self.max_memory_mb},
            )

        # --- Phase 1d: Register in DuckDB ---
        self._conn.register(alias, arrow_table)

        info: dict[str, Any] = {
            "alias": alias,
            "rows": arrow_table.num_rows,
            "columns": arrow_table.schema.names,
            "memory_mb": memory_mb,
        }
        self._registered[alias] = info
        logger.info(
            "Registered BQ alias %r: %d rows, %.2f MiB",
            alias,
            arrow_table.num_rows,
            memory_mb,
        )
        return info

    # ------------------------------------------------------------------
    # Phase 2
    # ------------------------------------------------------------------

    def execute(self, sql: str) -> dict[str, Any]:
        """Execute SQL against DuckDB (which may reference registered BQ views).

        Args:
            sql: SQL query to execute. Must pass the SQL blocklist.

        Returns:
            ``{columns, rows, row_count, truncated, bq_stats}``

        Raises:
            RemoteQueryError: If SQL is blocked or a DuckDB error occurs.
        """
        _validate_sql(sql)
        self._run_sql_gate(sql)

        try:
            rows, cutoff = cursor_rows(self._conn.execute(sql), self.max_result_rows, self.max_result_bytes)
            columns = [desc[0] for desc in self._conn.description] if self._conn.description else []
        except (RemoteQueryError, SourceAccessRefusal):
            raise
        except Exception as exc:
            raise RemoteQueryError(
                f"Query error: {exc}",
                error_type="query_error",
                details={"original_error": str(exc)},
            ) from exc

        # Serialize non-standard types (mirrors app/api/query.py lines 92-96)
        serializable_rows = []
        for row in rows:
            serializable_rows.append(
                [str(v) if v is not None and not isinstance(v, (int, float, bool, str)) else v for v in row]
            )

        return {
            "columns": columns,
            "rows": serializable_rows,
            "row_count": len(serializable_rows),
            "truncated": cutoff is not None,
            "bq_stats": {
                "registered_aliases": list(self._registered.keys()),
                "alias_count": len(self._registered),
            },
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _run_sql_gate(self, sql: str) -> None:
        from src.db import CatalogSnapshotUnavailable
        from src.sql_gate import (
            CatalogView,
            GatePrincipal,
            Refusal,
            catalog_unavailable_refusal,
            check_sql,
        )

        principal = GatePrincipal(
            is_admin=True,
            readable_views=frozenset(),
            internal_readable=lambda name: False,
            source_path_refusal=lambda catalog, schema, name: None,
        )
        try:
            view = CatalogView.from_connection(self._conn, extra_default_names=list(self._registered))
        except CatalogSnapshotUnavailable:
            refusal = catalog_unavailable_refusal()
            raise RemoteQueryError(
                refusal.message,
                error_type=refusal.code,
                details={"error": refusal.code, "status": refusal.status},
            ) from None
        result = check_sql(sql, view=view, principal=principal)
        if isinstance(result, Refusal):
            raise RemoteQueryError(
                result.message,
                error_type="query_error",
                details={"error": result.code, "status": result.status},
            )

    def _get_bq_client(self):
        """Lazy-resolve BqAccess on first use. Many tests construct RemoteQueryEngine
        for DuckDB-only paths and never touch BQ — those must not fail with not_configured.

        Translates ``BqAccessError`` (e.g. ``bq_lib_missing``, ``not_configured``) into
        ``RemoteQueryError(error_type="bq_error")`` to preserve the engine's existing
        contract with its callers.
        """
        if self._bq is None:
            from connectors.bigquery.access import BqAccessError, get_bq_access

            try:
                self._bq = get_bq_access()
            except BqAccessError as exc:
                raise RemoteQueryError(
                    f"BigQuery access unavailable: {exc.message}",
                    error_type="bq_error",
                    details={"kind": exc.kind, **exc.details},
                ) from exc
        try:
            return self._bq.client()
        except Exception as exc:
            from connectors.bigquery.access import BqAccessError

            if isinstance(exc, BqAccessError):
                raise RemoteQueryError(
                    f"BigQuery access unavailable: {exc.message}",
                    error_type="bq_error",
                    details={"kind": exc.kind, **exc.details},
                ) from exc
            raise
