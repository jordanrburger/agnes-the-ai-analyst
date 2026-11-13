"""Sync endpoints — manifest, trigger, sync-settings, table-subscriptions."""

import hashlib
import json
import logging
import os
import re
import subprocess
import threading
import time
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.auth.dependencies import _get_db, get_current_user
from app.instance_config import distribution_signed_urls_mode
from app.job_correlation import stamp_request_id
from app.utils import get_data_dir as _get_data_dir
from app.services import disk_guard_alert
from src import disk_guard
from src.audit_helpers import client_kind_from_user, log_safe
from src.distribution import cached_mirror_index
from src.object_store import ObjectStore, object_store
from src.rbac import get_accessible_tables
from src.repositories import (
    audit_repo,
    connection_secrets_repo,
    data_packages_repo,
    file_corpora_repo,
    jobs_repo,
    memory_domains_repo,
    profile_repo,
    source_connections_repo,
    sync_settings_repo,
    sync_state_repo,
    table_registry_repo,
    usage_repo,
    users_repo,
)
from src.scheduler import (
    MATERIALIZED_DEFAULT_SCHEDULE,
    effective_sync_schedule,
    filter_due_tables,
    is_table_due,
)
from src.sync_state_key import (
    KEY_KIND_UNKNOWN,
    fetch_sync_state_row_for_registry_row,
    is_orphan_sync_state_row,
    registry_row_for_sync_state_row,
    resolve_sync_state_key_and_kind,
    sync_state_row_for_registry_row,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/sync", tags=["sync"])

# Process-wide guard against overlapping `_run_sync` invocations. Two
# concurrent extractor subprocesses both write `extract.duckdb` and fight
# for its file lock — the first sync stalls, the second crashes, and the
# `/api/health` check times out long enough that Docker flips the
# container to `unhealthy`, which (behind a `reverse_proxy` upstream)
# bricks external traffic until contention drains.
#
# wave-2B: `POST /api/sync/trigger` no longer calls `_run_sync` inline via
# `BackgroundTasks` — it enqueues a `data-refresh` job (see `trigger_sync`
# below) that the worker loop's job handler
# (`app.worker.kinds._run_data_refresh`) executes, possibly in a different
# OS process on a role-split deployment. `_sync_lock` is therefore no
# longer the "is a sync in progress" signal for the trigger handler (the
# job queue's idempotency dedup is — reported via `enqueue()`'s
# `"deduped"` return key, see `JobsRepository.enqueue`'s docstring) — it
# is now purely defense-in-depth INSIDE `_run_sync` against two
# invocations racing within the SAME process (e.g. a same-process worker
# lane plus any lingering direct caller), same role it always had there.
_sync_lock = threading.Lock()

# Race-protection for ``GET /api/sync/status`` (the host-side
# ``agnes-auto-upgrade.sh`` defer probe, which polls this endpoint to avoid
# `docker compose up -d` SIGKILLing a mid-flight extractor). In the default
# single-container topology the worker loop runs in THIS SAME process, so
# `_sync_lock` still reflects real in-process sync activity once the worker
# claims the enqueued job — but that claim can now lag the trigger by up to
# a worker poll interval (previously: the few-hundred-ms gap between the
# trigger handler returning 200 and `BackgroundTasks` invoking `_run_sync`).
# Stamping `_recent_trigger_at` at trigger time still narrows that window
# for the common case (operator triggers, immediately polls status), even
# though it can no longer promise the tight bound the original comment
# described. ``_TRIGGER_HOLD_SEC`` is the width of that best-effort window.
_TRIGGER_HOLD_SEC = 30
_recent_trigger_at: float = 0.0  # monotonic clock; 0 = never triggered


def _file_hash(path: Path) -> str:
    if not path.exists():
        return ""
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_extractor_stats(stdout: str | None) -> dict | None:
    """Parse the Keboola extractor subprocess's stats dict back out of its
    stdout (#754).

    The subprocess (the inline ``-c`` script built in ``_run_sync``) prints
    exactly one line — ``print(json.dumps(result))`` — as the LAST thing it
    writes to stdout, right before exiting with a code computed by
    ``compute_exit_code``. It cannot write per-table failures to
    ``system.duckdb`` itself: the parent process holds that connection's
    lock for the duration of the sync (see the module docstring on
    ``_sync_lock``), so a second writer would fight it. This stdout line is
    therefore the only channel for ``{tables_extracted, tables_failed,
    errors: [{table, error}]}`` to reach the parent, which is what
    previously discarded per-table extractor errors, leaving `agnes admin`
    / the admin UI with no explanation for "N total, 0 synced" beyond a
    generic exit-code message.

    Defensive: a truncated/garbled/empty stdout (e.g. the subprocess was
    SIGKILLed mid-flush) returns ``None`` rather than raising — the caller
    already has an exit-code-derived fallback message.
    """
    if not stdout:
        return None
    for line in reversed(stdout.strip().splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except (ValueError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _materialize_table(
    *,
    table_id: str,
    sql: str,
    bq,
    output_dir: str,
    max_bytes: int | None,
    fetch_timeout_s: float | None = None,
    lineage: Any = None,
) -> dict:
    """Thin wrapper around `connectors.bigquery.extractor.materialize_query`
    so the trigger pass can be unit-tested by patching this seam without
    touching the real BqAccess factory or the duckdb import."""
    from connectors.bigquery.extractor import materialize_query

    return materialize_query(
        table_id=table_id,
        sql=sql,
        bq=bq,
        output_dir=output_dir,
        max_bytes=max_bytes,
        fetch_timeout_s=fetch_timeout_s,
        lineage=lineage,
    )


def _materialize_databricks_table(
    *,
    table_id: str,
    row: dict,
    client,
    catalog: str,
    output_dir: str,
    max_bytes: int | None,
    statement_timeout_s: float | None = None,
) -> dict:
    """Thin wrapper around `connectors.databricks.extractor.materialize_query`
    so the trigger pass can be unit-tested by patching this seam without a
    live warehouse — same role `_materialize_table` plays for BQ."""
    from connectors.databricks.extractor import materialize_query

    return materialize_query(
        table_id=table_id,
        client=client,
        output_dir=output_dir,
        source_query=row.get("source_query"),
        catalog=catalog,
        bucket=row.get("bucket"),
        source_table=row.get("source_table"),
        max_bytes=max_bytes,
        statement_timeout_s=statement_timeout_s,
    )


def _is_permanent_upstream_error(exc: Exception) -> bool:
    """True when retrying the table can never succeed — the upstream object
    is gone (Keboola Storage ``storage.tables.notFound`` → HTTP 404, e.g. a
    table deleted or moved to another bucket after registration).

    Used to stamp ``permanent: True`` on the per-table error entry so
    ``_run_sync`` can exclude these from the job-failure decision: a
    ``data-refresh`` job that retries a deleted upstream table stays red
    forever and masks real (transient) failures from monitoring. The fix for
    a permanent failure is registry surgery (re-point or unregister), which a
    retry loop cannot perform.
    """
    from connectors.keboola.storage_api import StorageApiError

    return isinstance(exc, StorageApiError) and exc.status == 404


class _KeboolaCredentialError(Exception):
    """No resolvable Keboola ``stack_url``/token for a sync pass.

    Raised by ``_resolve_keboola_credentials`` — callers must record a
    per-row/per-group error and skip the row rather than falling back to a
    different credential. A Keboola connection is per-project; silently
    substituting a different token (or the instance's global one) extracts
    the WRONG project's data instead of failing loudly (#B2)."""


def _resolve_keboola_credentials(conn_id: str | None) -> tuple:
    """Resolve ``(stack_url, token)`` for a Keboola sync pass.

    ``conn_id=None`` resolves the instance-level/global credential —
    ``data_source.keboola.stack_url`` + the configured token env var
    (``KEBOOLA_STORAGE_TOKEN`` by default), vault fallback last. This is
    today's unscoped, backwards-compatible path — unchanged.

    A non-null ``conn_id`` resolves the NAMED ``source_connections`` row:
    vault takes priority (``connection_secrets_repo().get(conn_id)``),
    falling back to the env var named in the row's own ``token_env``.

    Always raises ``_KeboolaCredentialError`` rather than returning a
    partial/empty pair, so every caller fails loudly instead of guessing.

    Shared by ``_run_materialized_pass`` (materialized rows) and
    ``_run_sync``'s extractor-subprocess dispatch (local/remote rows) —
    the two Keboola sync passes that both need a per-``connection_id``
    credential (#B2 — pre-fix only the materialized pass resolved one; the
    extractor subprocess used a single global env pair for every row).

    Both branches resolve an env-var NAME that came from admin-writable
    config, so both read it only when
    :func:`src.orchestrator_security.is_config_secret_env_allowed` allows the
    name — the row branch inline (mirroring
    ``app/api/admin_source_connections.py::_resolve_token``), the
    instance-level branch by delegating the whole fallback to
    ``app.datasource_secrets.keboola_instance_token``, which is where that
    3-step order and its gate now live for every caller (#2514).
    """
    if conn_id:
        sc = source_connections_repo().get(conn_id)
        if not sc:
            raise _KeboolaCredentialError(f"connection_id {conn_id!r} not found in source_connections")
        sc_url = sc["config"].get("stack_url", "")
        sc_token = connection_secrets_repo().get(conn_id) or _row_token_from_env(conn_id, sc.get("token_env") or "")
        if not (sc_url and sc_token):
            raise _KeboolaCredentialError(f"connection {conn_id!r} missing URL or token")
        return sc_url, sc_token

    from app.datasource_secrets import keboola_instance_token
    from app.instance_config import get_value

    sc_url = get_value("data_source", "keboola", "stack_url", default="") or os.environ.get("KEBOOLA_STACK_URL", "")
    token_env = (
        get_value("data_source", "keboola", "token_env", default="KEBOOLA_STORAGE_TOKEN") or "KEBOOLA_STORAGE_TOKEN"
    )
    sc_token, _provenance = keboola_instance_token(token_env)
    if not (sc_url and sc_token):
        raise _KeboolaCredentialError(
            f"Keboola URL/token not configured (data_source.keboola.stack_url + env {token_env})"
        )
    return sc_url, sc_token


def _row_token_from_env(conn_id: str, token_env: str) -> str:
    """A ``source_connections`` row's ``token_env`` value, for an allowlisted
    name only.

    ``token_env`` is admin-writable, and its value leaves the process as the
    ``X-StorageApi-Token`` header against the row's own ``stack_url``. Create
    and update already refuse an off-allowlist name
    (``app/api/admin_source_connections.py::_reject_disallowed_token_env``),
    and ``_resolve_token`` in that same module re-checks at use time so a row
    written before that guard cannot leak one; this is the third reader of the
    same field and gets the same use-time check rather than trusting the row.
    """
    if not token_env:
        return ""
    from src.orchestrator_security import is_config_secret_env_allowed

    if not is_config_secret_env_allowed(token_env):
        logger.warning(
            "connection %s: token_env %r is not on the config-secret allowlist; "
            "refusing to read it (add it to AGNES_CONFIG_SECRET_ENVS or use a vault secret)",
            conn_id,
            token_env,
        )
        return ""
    return os.environ.get(token_env, "")


def _skip_bigquery_materialize_in_passthrough(
    ref_name: str, row: dict, sync_key: str, sync_kind: str | None, state, summary: dict
) -> None:
    from src import audit_helpers

    logger.warning(
        "materialize: skipping BigQuery table %s — BigQuery reads as each person (passthrough), "
        "so no service-account copy is written; re-register it with query_mode='remote'",
        ref_name,
    )
    summary["skipped"].append({"table": ref_name, "reason": "bigquery_passthrough"})
    state.set_skipped(sync_key, "bigquery_passthrough", key_kind=sync_kind)
    audit_helpers.log_safe(
        user_id=None,
        action="source_access.materialize_skipped",
        resource=f"table:{row.get('id') or ref_name}"[:256],
        params={"table": ref_name, "connection": "bigquery", "reason": "passthrough"},
    )


def _begin_disk_guard_pass() -> disk_guard.DiskBudget | None:
    from connectors.keboola.storage_api import get_temp_root

    return disk_guard.begin_budget(_get_data_dir(), get_temp_root())


def _record_disk_wait(state, sync_key: str, sync_kind: str, state_row: dict | None, low: disk_guard.LowDisk) -> None:
    reason, wait_until, wait_state = disk_guard.wait_record(state_row, low, datetime.now(UTC))
    disk_guard_alert.note_wait()
    state.set_skipped(sync_key, reason, key_kind=sync_kind, wait_until=wait_until, wait_state=wait_state)


def _waiting_keys_not_released(registry_rows: list, synced_table_names: set) -> frozenset[str]:
    registry_by_name = {r["name"]: r for r in registry_rows}
    released = {resolve_sync_state_key_and_kind(name, registry_by_name.get(name))[0] for name in synced_table_names}
    return frozenset(disk_guard.waiting_keys(sync_state_repo().get_all_states()) - released)


def _keboola_local_path(row: dict) -> str | None:
    from app.switches import switch_value

    if (row.get("sync_strategy") or "full_refresh") != "full_refresh":
        return None
    if switch_value("keboola_export_full_refresh"):
        return disk_guard.PATH_STORAGE_EXPORT
    return disk_guard.PATH_LEGACY_DOWNLOAD if row.get("where_filters") else disk_guard.PATH_EXTENSION


def _last_known_size(state_row: dict | None) -> int | None:
    if not state_row:
        return None
    return state_row.get("file_size_bytes") or state_row.get("uncompressed_size_bytes") or None


def _last_scratch_peak(state_row: dict | None) -> int | None:
    return (state_row or {}).get("scratch_peak_bytes")


def _record_scratch_peak(
    state, sync_key: str, table: str, path: str | None, peak: int, output_bytes: int | None
) -> None:
    try:
        state.set_scratch_peak(sync_key, peak)
    except Exception:
        logger.exception("could not record the scratch peak of %s", table)
        return
    logger.info(
        "Scratch peak %s: path=%s output_bytes=%s scratch_peak_bytes=%d", table, path or "unknown", output_bytes, peak
    )


def _record_extractor_scratch_peaks(registry_rows: list, peaks: dict[str, int]) -> None:
    if not peaks:
        return
    try:
        state = sync_state_repo()
        registry_by_name = {r["name"]: r for r in registry_rows}
        for name, peak in peaks.items():
            row = registry_by_name.get(name)
            sync_key, _ = resolve_sync_state_key_and_kind(name, row)
            stored = state.get_table_state(sync_key) or {}
            _record_scratch_peak(
                state, sync_key, name, _keboola_local_path(row) if row else None, peak, stored.get("file_size_bytes")
            )
    except Exception:
        logger.exception("could not record the scratch peaks of this sync")


def _keboola_storage_sizes(rows: list) -> dict[str | None, dict[str, int]]:
    from connectors.keboola.extract_init import group_keboola_rows_by_connection
    from connectors.keboola.size_probe import table_sizes

    sizes: dict[str | None, dict[str, int]] = {}
    for conn_id in group_keboola_rows_by_connection(rows):
        try:
            url, token = _resolve_keboola_credentials(conn_id)
        except Exception as exc:
            logger.warning("Keboola table size probe skipped (%s)", type(exc).__name__)
            continue
        sizes[conn_id] = table_sizes(url, token)
    return sizes


def _hold_keboola_rows_for_disk(table_configs: list, state_repo, budget: disk_guard.DiskBudget) -> list[str]:
    from connectors.keboola.size_probe import full_table_id

    candidates = [tc for tc in table_configs if _is_keboola_row(tc) and (tc.get("query_mode") or "local") == "local"]
    estimated = budget.headroom_bytes >= 0 and any(_keboola_local_path(tc) for tc in candidates)
    sizes = _keboola_storage_sizes(candidates) if estimated else {}
    held_ids: set[int] = set()
    names: list[str] = []
    for tc in candidates:
        name = tc.get("name") or tc.get("id")
        sync_key, sync_kind = resolve_sync_state_key_and_kind(name, tc)
        state_row = fetch_sync_state_row_for_registry_row(tc, state_repo.get_table_state)
        need = disk_guard.estimate_need_bytes(
            "keboola",
            _keboola_local_path(tc),
            storage_size_bytes=sizes.get(tc.get("connection_id"), {}).get(full_table_id(tc)),
            last_size_bytes=_last_known_size(state_row),
            last_scratch_peak_bytes=_last_scratch_peak(state_row),
        )
        low = budget.admit(need)
        if low is None:
            continue
        _record_disk_wait(state_repo, sync_key, sync_kind, state_row, low)
        held_ids.add(id(tc))
        names.append(name)
    table_configs[:] = [tc for tc in table_configs if id(tc) not in held_ids]
    return names


def _run_materialized_pass(
    conn: duckdb.DuckDBPyConnection,
    bq,
    tables: list[str] | None = None,
    source_type: str | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """Walk `table_registry` for `query_mode='materialized'` rows and run any
    that are due, dispatching by ``source_type`` to the correct connector's
    materialize_query. Honors per-table `sync_schedule` via `is_table_due()`,
    computes the file hash inline, and updates `sync_state` so the manifest
    can serve the row to `agnes pull` without re-hashing on every request.

    ``tables`` (when not None) restricts the pass to a specific subset —
    targeted re-syncs from the operator (POST /api/sync/trigger with a
    body) need this, otherwise an admin asking to re-sync `kbc_job` would
    re-process every other materialized row that's also due. Matched
    against both the registry id and name (admins often pass either).
    A row that survives this filter (i.e. is explicitly targeted) also
    BYPASSES the `sync_schedule` `due_check` gate below (#1620) — an
    operator naming a specific table is a bounded, explicit request and
    must not be silently dropped by the routine hourly cadence just
    because a prior sync attempt already stamped `sync_state`. An
    untargeted sweep (`tables=None`) still honors `due_check` exactly as
    before.

    ``source_type`` (when not None) restricts the pass to rows whose
    registry ``source_type`` matches — the partial-rebuild path
    (POST /api/sync/trigger?source=bigquery) uses it so a BQ-only
    rebuild leaves Keboola materialized rows untouched, and vice versa.

    BigQuery rows go through BqAccess + bigquery_query() (jobs API),
    optionally cost-guarded by ``max_bytes_per_materialize``.
    Keboola rows go through KeboolaAccess + ATTACH-and-COPY, no
    guardrail (extension has no dry-run primitive).
    Databricks rows go through the Statement Execution API client
    (``connectors/databricks``), result-size-capped by
    ``data_source.databricks.max_bytes_per_materialize`` (the API's
    byte_limit — no dry-run primitive exists there either).

    Returns:
        ``{"materialized": [ids], "skipped": [ids], "errors": [{table, error}]}``

    Errors are aggregated per row — one budget-blown table doesn't stop a
    healthy sibling. ``MaterializeBudgetError`` is caught and rendered with
    its structured fields so operator alerting can pick out the cap-vs-actual
    bytes from the log line.

    #754: skip reasons bounded enough to be worth persisting across a
    process restart (``source_filter``, ``not_in_target``, ``in_flight``)
    are ALSO written to ``sync_state`` via ``state.set_skipped(...)`` so
    ``GET /api/admin/registry`` / ``agnes admin list-tables`` can explain
    a "0 synced" run. The routine per-tick ``due_check`` skip is
    deliberately NOT persisted — it fires on nearly every scheduler tick
    for every scheduled table and would otherwise turn every tick into an
    UPDATE storm for information the row's own ``last_sync`` already
    conveys.
    """
    from app.instance_config import get_value
    from connectors.bigquery.extractor import MaterializeBudgetError, MaterializeInFlightError

    bq_output_dir = str(Path(_get_data_dir()) / "extracts" / "bigquery")
    kb_output_dir = Path(_get_data_dir()) / "extracts" / "keboola" / "data"
    dbx_output_dir = str(Path(_get_data_dir()) / "extracts" / "databricks")
    sf_output_dir = str(Path(_get_data_dir()) / "extracts" / "snowflake")
    ce_output_dir = str(Path(_get_data_dir()) / "extracts" / "claude_enterprise")

    # Sentinel: max_bytes <= 0 (or None) disables the guardrail. `get_value()`
    # treats YAML `null` as "missing" → returns the default; operators must use
    # the explicit `0` sentinel to disable. See config/instance.yaml.example.
    # YAML accepts floats too (e.g. `10737418240.0`), and operators may
    # write `1e10` for readability; coerce to int and tolerate non-numeric
    # entries by falling through to the disable path with a warning.
    raw_max = get_value(
        "data_source",
        "bigquery",
        "max_bytes_per_materialize",
        default=10 * 2**30,
    )
    try:
        n = int(raw_max) if raw_max is not None else 0
    except (TypeError, ValueError):
        logger.warning(
            "data_source.bigquery.max_bytes_per_materialize is not numeric "
            "(%r); cost guardrail disabled. Set an integer or 0 to disable.",
            raw_max,
        )
        n = 0
    bq_max_bytes = n if n > 0 else None

    # Fetch-phase watchdog for the COPY's client-side result download —
    # the phase the BQ extension's own timeout does not cover. Default
    # 15 min (a healthy fetch of a multi-hundred-MB result is ~1 min; a
    # wedged stream otherwise holds the per-table lock for hours and
    # starves the daily schedule). Explicit `0` disables.
    raw_fetch_timeout = get_value(
        "data_source",
        "bigquery",
        "materialize_fetch_timeout_seconds",
        default=900,
    )
    try:
        t = float(raw_fetch_timeout) if raw_fetch_timeout is not None else 900.0
    except (TypeError, ValueError):
        logger.warning(
            "data_source.bigquery.materialize_fetch_timeout_seconds is not "
            "numeric (%r); using the 900s default. Set a number of seconds "
            "or 0 to disable.",
            raw_fetch_timeout,
        )
        t = 900.0
    bq_fetch_timeout_s = t if t > 0 else None

    # Databricks guardrails. No dry-run primitive exists on the Statement
    # Execution API, so the cap bounds the RESULT size via the API's
    # byte_limit (manifest flagged `truncated` past it → MaterializeBudgetError
    # in the extractor), not the scanned bytes the way BQ's dry-run does.
    raw_dbx_max = get_value(
        "data_source",
        "databricks",
        "max_bytes_per_materialize",
        default=10 * 2**30,
    )
    try:
        n = int(raw_dbx_max) if raw_dbx_max is not None else 0
    except (TypeError, ValueError):
        logger.warning(
            "data_source.databricks.max_bytes_per_materialize is not numeric "
            "(%r); cost guardrail disabled. Set an integer or 0 to disable.",
            raw_dbx_max,
        )
        n = 0
    dbx_max_bytes = n if n > 0 else None

    # Client-side deadline on the statement poll loop — a wedged warehouse
    # statement is cancelled and surfaced instead of holding the pass.
    raw_dbx_timeout = get_value(
        "data_source",
        "databricks",
        "statement_timeout_seconds",
        default=900,
    )
    try:
        t = float(raw_dbx_timeout) if raw_dbx_timeout is not None else 900.0
    except (TypeError, ValueError):
        logger.warning(
            "data_source.databricks.statement_timeout_seconds is not numeric "
            "(%r); using the 900s default. Set a number of seconds or 0 to disable.",
            raw_dbx_timeout,
        )
        t = 900.0
    dbx_statement_timeout_s = t if t > 0 else None

    # Snowflake guardrails (result-size cap, not a dry-run scan cap).
    raw_sf_max = get_value(
        "data_source",
        "snowflake",
        "max_bytes_per_materialize",
        default=10 * 2**30,
    )
    try:
        n = int(raw_sf_max) if raw_sf_max is not None else 0
    except (TypeError, ValueError):
        logger.warning(
            "data_source.snowflake.max_bytes_per_materialize is not numeric "
            "(%r); cost guardrail disabled. Set an integer or 0 to disable.",
            raw_sf_max,
        )
        n = 0
    sf_max_bytes = n if n > 0 else None

    # Lazily-built Databricks client — one per pass, first databricks row
    # constructs it; a misconfigured instance yields per-row errors instead
    # of failing the whole pass (mirrors the Keboola client cache below).
    databricks_client = None
    databricks_client_error: str | None = None
    databricks_catalog = ""

    # Lazily-resolved Snowflake settings — first snowflake row resolves once.
    sf_settings: dict | None = None
    sf_settings_error: str | None = None

    registry = table_registry_repo()
    state = sync_state_repo()

    # `skipped_unchanged`: the `on_change` Keboola rows Storage proved
    # unchanged this pass (also listed in `skipped` with reason
    # `unchanged_upstream`); `_run_sync` folds them into the job result's
    # tally next to the extractor path's.
    summary = {"materialized": [], "skipped": [], "errors": [], "skipped_unchanged": []}
    # Per-connection-id cache of KeboolaStorageClient instances.
    # Keyed by connection_id (str) or None for the global/instance token.
    # A single client is shared across all rows that share the same
    # connection_id — requests.Session inside it reuses the HTTP keep-alive
    # pool across rows, same as the old single-client pattern.
    keboola_clients: dict = {}
    # The stack URL each cached client was built for — the change check
    # binds its records to stack + project, and only the URL says which.
    keboola_urls: dict = {}
    kb_change_check = _KeboolaMaterializedChangeCheck(kb_output_dir)

    # Targeted-trigger filter. Compare against both id and name so an admin
    # who passes either form (the registry id slug, or the human-friendly
    # name) gets the same result. `None` means "no filter — process all
    # due materialized rows".
    target_set: set | None = set(tables) if tables is not None else None
    from src.source_access.modes import ModeResolver
    from src.source_access.refusals import EnforcementUnresolvable

    mode_resolver: ModeResolver | None = None

    disk_guard_on = disk_guard.enabled()
    disk_budget = _begin_disk_guard_pass()
    waiting_keys = disk_guard.waiting_keys(state.get_all_states()) if disk_guard_on else set()

    for row in registry.list_all():
        _raise_if_cancelled(cancel_event)
        if row.get("query_mode") != "materialized":
            continue

        # The parquet filename (and the manifest's flat `tables{}` key) is
        # keyed by `table_registry.name` (matches Keboola's `_meta.
        # table_name`) — that convention is unrelated to this key and
        # stays untouched; `_build_manifest_for_user` resolves it off the
        # registry row, not off `sync_state.table_id`.
        ref_name = row["name"]
        # B1: `sync_state.table_id` / `sync_history.table_id` are keyed by
        # the registry `id` — every admin-status reader (`/api/admin/
        # registry`, the data-sources pipeline strip, the Tables lens'
        # delivery map) joins sync state against the registry on `id`, and
        # pre-fix this row wrote under `name`, so a table registered with a
        # display name that isn't already a valid id (spaces, uppercase —
        # e.g. `name="Web Sessions"`, id `web_sessions`) showed healthy sync
        # status on one surface and "never synced" on another for the exact
        # same sync. `row` is already the registry row, so this is a plain
        # field read, not a second lookup — see `resolve_sync_state_key`
        # for the name-only variant `_update_sync_state` uses.
        # `row` IS the registry row, so this always takes the id branch —
        # `sync_kind` is 'id'. It is threaded anyway (#2606) rather than
        # hard-coded, so the provenance a row carries always comes from the
        # one resolver that decided it.
        sync_key, sync_kind = resolve_sync_state_key_and_kind(ref_name, row)

        # Partial-rebuild scoping (POST /api/sync/trigger?source=…). Compute
        # the row's source_type once, with the same `or "bigquery"` legacy
        # default the dispatch below uses, so the filter and the dispatch
        # agree on how a NULL-source_type row is classified.
        row_source_type = row.get("source_type") or "bigquery"  # legacy default
        if source_type is not None and row_source_type != source_type:
            summary["skipped"].append({"table": ref_name, "reason": "source_filter"})
            # Persisted (#754) — a partial `?source=` rebuild is an explicit,
            # bounded-frequency request (not a routine per-tick skip), so an
            # operator later looking at `GET /api/admin/registry` for "why
            # didn't this sync" sees the real reason instead of a stale row.
            if sync_key not in waiting_keys:
                state.set_skipped(sync_key, "source_filter", key_kind=sync_kind)
            continue

        # `explicitly_targeted` is True once we know this row survived the
        # `target_set` filter above — i.e. the operator named this exact
        # table (by id or name), not a routine untargeted sweep.
        explicitly_targeted = target_set is not None
        if explicitly_targeted and not (ref_name in target_set or row.get("id") in target_set):
            summary["skipped"].append({"table": ref_name, "reason": "not_in_target"})
            if sync_key not in waiting_keys:
                state.set_skipped(sync_key, "not_in_target", key_kind=sync_kind)
            continue

        # #2606: resolve the ROW, not a bare keyed read. This is the
        # materialized pass's OWN cadence gate — `filter_due_tables` guards
        # the connector path, this one guards this path — so the same
        # collision has the same teeth here: an orphan named after this
        # table's id, stamped `key_kind='name'`, would keep supplying a
        # recent `last_sync` and the table's parquet would never be
        # rematerialized. `row` IS the registry row, so the resolver takes
        # the id branch and refuses a row that says it is not ours.
        state_row = fetch_sync_state_row_for_registry_row(row, state.get_table_state) or {}
        last = state_row.get("last_sync")
        last_iso = last.isoformat() if last else None
        # Per-table schedule wins; fall through to AGNES_DEFAULT_SYNC_SCHEDULE
        # (operator override), then to ``every 1h`` (OSS-historical default).
        # The env knob lets a deployment dial down the platform-wide refresh
        # cadence without having to PUT every registry row — useful when
        # data freshness budget is "once per day" and the hourly default
        # over-fetches.
        # `effective_sync_schedule` is also what the admin registry and both
        # catalogs label the row with, so the cadence shown is the cadence run.
        schedule = effective_sync_schedule(row) or MATERIALIZED_DEFAULT_SCHEDULE
        # #1620: the `due_check` cadence gate exists for the routine,
        # untargeted sweep (scheduler tick / unscoped `POST /api/sync/
        # trigger`) — it must NOT swallow an explicit, bounded operator
        # request naming this exact table (`agnes admin sync <table>`).
        # Without this bypass, a table whose `sync_state.last_sync` was
        # already stamped (even by a prior attempt that produced nothing
        # useful — e.g. before its `query_mode`/`source_query` were fixed)
        # would silently skip every re-sync attempt within the schedule
        # window, no matter how many times an operator retriggered it.
        waiting_row = disk_guard_on and disk_guard.is_waiting(state_row)
        if not explicitly_targeted and not waiting_row and not is_table_due(schedule, last_iso):
            summary["skipped"].append({"table": ref_name, "reason": "due_check"})
            continue

        if disk_guard_on:
            if not explicitly_targeted and disk_guard.wait_pending(state_row, datetime.now(UTC)):
                summary["skipped"].append({"table": ref_name, "reason": "wait_timer"})
                continue
            low_disk = (
                disk_budget.admit(
                    disk_guard.estimate_need_bytes(
                        row_source_type,
                        disk_guard.PATH_MATERIALIZE,
                        last_size_bytes=_last_known_size(state_row),
                        last_scratch_peak_bytes=_last_scratch_peak(state_row),
                    )
                )
                if disk_budget is not None
                else None
            )
            if low_disk is not None:
                _record_disk_wait(state, sync_key, sync_kind, state_row, low_disk)
                summary["skipped"].append({"table": ref_name, "reason": "waiting_for_disk"})
                summary.setdefault("waiting_for_disk", []).append(ref_name)
                continue

        if row_source_type == "bigquery":
            try:
                mode_resolver = mode_resolver or ModeResolver()
                reads_as_person = mode_resolver.is_passthrough(row)
            except EnforcementUnresolvable:
                logger.exception("materialize %s: enforcement mode unresolvable; not run", ref_name)
                summary["skipped"].append({"table": ref_name, "reason": "enforcement_unresolvable"})
                continue
            if reads_as_person:
                _skip_bigquery_materialize_in_passthrough(ref_name, row, sync_key, sync_kind, state, summary)
                continue

        scratch_peak: int | None = None
        # Dispatch by source_type. BQ rows keep using `_materialize_table`
        # (the existing test seam); Keboola rows use the new Keboola
        # materialize_query via a lazily-initialized KeboolaAccess.
        try:
            if row_source_type == "bigquery":
                from src.source_access import stored_results

                stats = _materialize_table(
                    table_id=ref_name,
                    sql=row["source_query"],
                    bq=bq,
                    output_dir=bq_output_dir,
                    max_bytes=bq_max_bytes,
                    fetch_timeout_s=bq_fetch_timeout_s,
                    lineage=stored_results.MaterializedLineage(str(row["id"])),
                )
            elif row_source_type == "keboola":
                conn_id = row.get("connection_id")
                if conn_id not in keboola_clients:
                    from connectors.keboola.storage_api import KeboolaStorageClient

                    try:
                        sc_url, sc_token = _resolve_keboola_credentials(conn_id)
                    except _KeboolaCredentialError as cred_err:
                        summary["errors"].append({"table": ref_name, "error": str(cred_err)})
                        state.set_error(sync_key, str(cred_err), key_kind=sync_kind)
                        continue
                    keboola_clients[conn_id] = KeboolaStorageClient(
                        url=sc_url,
                        token=sc_token,
                    )
                    keboola_urls[conn_id] = sc_url
                keboola_access = keboola_clients[conn_id]
                # TEAG-45: an `on_change` row passed `is_table_due` above on
                # purpose — THIS is where "did it change" is decided for a
                # materialized row. A targeted trigger bypasses it, as it
                # bypasses `_drop_unchanged_keboola_rows`.
                if not explicitly_targeted and not waiting_row:
                    unchanged = kb_change_check.unchanged(row, state_row, keboola_access, keboola_urls.get(conn_id))
                    if unchanged is not None:
                        summary["skipped"].append({"table": ref_name, "reason": "unchanged_upstream"})
                        summary["skipped_unchanged"].append(unchanged)
                        continue
                kb_output_dir.mkdir(parents=True, exist_ok=True)
                from connectors.keboola.extractor import (
                    materialize_query as kb_materialize_query,
                )
                from connectors.keboola.scratch_meter import measure_scratch

                # Storage API needs the bucket+table split — registry rows
                # carry both fields per the standard register-table schema.
                bucket = row.get("bucket", "")
                source_table = row.get("source_table") or ref_name
                if not bucket:
                    summary["errors"].append(
                        {
                            "table": ref_name,
                            "error": (
                                "materialized keboola row is missing 'bucket'; re-register with --bucket <in.c-...>"
                            ),
                        }
                    )
                    continue
                # Taken BEFORE the export: the change check compares Storage
                # against when the snapshot was requested, not when the
                # parquet landed (see `_KeboolaMaterializedChangeCheck`).
                kb_started_at = datetime.now(UTC)
                with measure_scratch() as scratch:
                    kb_stats = kb_materialize_query(
                        table_id=ref_name,
                        bucket=bucket,
                        source_table=source_table,
                        source_query=row.get("source_query"),
                        storage_client=keboola_access,
                        output_dir=kb_output_dir,
                    )
                scratch_peak = scratch.peak
                kb_change_check.record_extracted(row, keboola_access, keboola_urls.get(conn_id), kb_started_at)
                # Normalize Keboola materialize_query output to the shape the
                # BQ branch uses for downstream sync_state updates. KB returns
                # {table_id, path, rows, bytes, md5}; map to
                # {rows, size_bytes, hash}.
                stats = {
                    "rows": kb_stats["rows"],
                    "size_bytes": kb_stats["bytes"],
                    "hash": kb_stats["md5"],
                    "query_mode": "materialized",
                }
            elif row_source_type == "databricks":
                if databricks_client is None and databricks_client_error is None:
                    from connectors.databricks.semantic_layer import (
                        resolve_databricks_settings,
                    )

                    settings = resolve_databricks_settings()
                    if settings is None:
                        databricks_client_error = (
                            "Databricks not configured for materialized path "
                            "(data_source.databricks.host + warehouse_id + "
                            "DATABRICKS_TOKEN env/vault secret)"
                        )
                    else:
                        from connectors.databricks.client import (
                            DatabricksStatementClient,
                        )

                        try:
                            databricks_client = DatabricksStatementClient(
                                host=settings["host"],
                                token=settings["token"],
                                warehouse_id=settings["warehouse_id"],
                            )
                            databricks_catalog = settings.get("catalog") or ""
                        except ValueError as e:
                            databricks_client_error = f"Databricks client init failed: {e}"
                if databricks_client is None:
                    summary["errors"].append({"table": ref_name, "error": databricks_client_error})
                    state.set_error(sync_key, databricks_client_error, key_kind=sync_kind)
                    continue
                stats = _materialize_databricks_table(
                    table_id=ref_name,
                    row=row,
                    client=databricks_client,
                    catalog=databricks_catalog,
                    output_dir=dbx_output_dir,
                    max_bytes=dbx_max_bytes,
                    statement_timeout_s=dbx_statement_timeout_s,
                )
            elif row_source_type == "snowflake":
                if sf_settings is None and sf_settings_error is None:
                    from connectors.snowflake.settings import resolve_snowflake_settings

                    sf_settings = resolve_snowflake_settings()
                    if sf_settings is None:
                        sf_settings_error = (
                            "Snowflake not configured for materialized path "
                            "(data_source.snowflake.* + SNOWFLAKE_PASSWORD env/vault secret)"
                        )
                if sf_settings is None:
                    summary["errors"].append({"table": ref_name, "error": sf_settings_error})
                    state.set_error(sync_key, sf_settings_error, key_kind=sync_kind)
                    continue
                from connectors.snowflake.extractor import materialize_query as sf_materialize_query

                stats = sf_materialize_query(
                    table_id=ref_name,
                    output_dir=sf_output_dir,
                    source_query=row.get("source_query"),
                    database=sf_settings.get("database"),
                    bucket=row.get("bucket"),
                    source_table=row.get("source_table"),
                    settings=sf_settings,
                    max_bytes=sf_max_bytes,
                )
            elif row_source_type == "claude_enterprise":
                from app.switches import switch_value

                if not switch_value("claude_enterprise_analytics"):
                    summary["skipped"].append({"table": ref_name, "reason": "feature_disabled"})
                    continue
                from connectors.claude_enterprise.extractor import materialize_query as ce_materialize_query
                from connectors.claude_enterprise.settings import resolve_claude_enterprise_settings

                ce_settings = resolve_claude_enterprise_settings(row.get("connection_id"))
                if ce_settings is None:
                    ce_error = "Claude Enterprise connection missing or its API key is not stored"
                    summary["errors"].append({"table": ref_name, "error": ce_error})
                    state.set_error(sync_key, ce_error, key_kind=sync_kind)
                    continue
                stats = ce_materialize_query(
                    table_id=ref_name,
                    output_dir=ce_output_dir,
                    source_table=row.get("source_table"),
                    settings=ce_settings,
                )
            else:
                summary["errors"].append(
                    {
                        "table": ref_name,
                        "error": (f"materialized path not supported for source_type={row_source_type!r}"),
                    }
                )
                continue
        except MaterializeInFlightError:
            # In-flight on a sibling worker / scheduler tick — treat as
            # 'skipped, in-flight'. Do NOT call state.set_error: that
            # would flip status='error' on a healthy concurrent run and
            # the registry UI would surface a false-positive failure.
            # set_skipped (#754) persists the same non-error distinction so
            # `GET /api/admin/registry` explains the miss instead of leaving
            # the row's prior state unexplained.
            summary["skipped"].append({"table": ref_name, "reason": "in_flight"})
            state.set_skipped(sync_key, "in_flight", key_kind=sync_kind)
            continue
        except MaterializeBudgetError as e:
            logger.warning(
                "Materialize cap exceeded for %s: %s bytes > %s bytes",
                e.table_id,
                f"{e.current:,}",
                f"{e.limit:,}",
            )
            summary["errors"].append(
                {
                    "table": ref_name,
                    "error": str(e),
                    "current": e.current,
                    "limit": e.limit,
                }
            )
            # Persist the failure so `GET /api/admin/registry` can surface
            # `last_sync_error` to the admin UI / `agnes admin status`.
            # Without this, scheduler stderr was the only place the cap
            # failure showed up and operators had no API path to it.
            state.set_error(sync_key, str(e), key_kind=sync_kind)
            continue
        except Exception as e:
            logger.exception("Materialize failed for %s", ref_name)
            entry: dict = {"table": ref_name, "error": str(e)}
            if _is_permanent_upstream_error(e):
                # Upstream object is gone — retries can't heal this row, so
                # mark it permanent; _run_sync excludes these from the
                # job-failure decision (registry surgery is the fix, not a
                # retry). sync_state still records the error below, so the
                # admin registry UI keeps surfacing it per-table.
                entry["permanent"] = True
            summary["errors"].append(entry)
            state.set_error(sync_key, str(e), key_kind=sync_kind)
            continue

        # `materialize_query` returns the parquet's MD5 inline — hashing
        # there means we don't re-read a multi-GB file on the request
        # thread. Fallback to `_file_hash(parquet_path)` if for some
        # reason the stats dict didn't carry it (defensive).
        parquet_hash = stats.get("hash")
        if not parquet_hash:
            # Keyed by source_type rather than an if/elif chain with a
            # Keboola `else`: a connector added later would otherwise
            # silently inherit the Keboola directory and hash a path that
            # does not exist (which is exactly what Snowflake rows did).
            # An unknown source_type is surfaced as a per-row error instead
            # of being hashed against a guessed directory.
            output_dir_for_hash = {
                "bigquery": bq_output_dir,
                "databricks": dbx_output_dir,
                "snowflake": sf_output_dir,
                "claude_enterprise": ce_output_dir,
                "keboola": str(kb_output_dir.parent),
            }.get(row_source_type)
            if output_dir_for_hash is None:
                summary["errors"].append(
                    {
                        "table": ref_name,
                        "error": (
                            "materialize returned no hash and no extract directory is "
                            f"mapped for source_type={row_source_type!r}"
                        ),
                    }
                )
                continue
            parquet_path = Path(output_dir_for_hash) / "data" / f"{ref_name}.parquet"
            parquet_hash = _file_hash(parquet_path)
        # `update_sync` resets `status='ok'` / `error=NULL` on the upsert
        # path (its argument defaults), so a row that previously errored
        # has the failure cleared by this call. No separate clear_error
        # needed here — the test invariant is that a successful materialize
        # leaves status='ok' and error='', which `update_sync` already
        # establishes.
        state.update_sync(
            table_id=sync_key,
            rows=stats["rows"],
            file_size_bytes=stats["size_bytes"],
            hash=parquet_hash,
            key_kind=sync_kind,
        )
        if scratch_peak is not None:
            _record_scratch_peak(
                state, sync_key, ref_name, disk_guard.PATH_MATERIALIZE, scratch_peak, stats["size_bytes"]
            )
        # #3077: the pass summary only counts tables. One line per table is
        # what lets an operator prove afterwards that a given table refreshed.
        logger.info(
            "Materialized %s: %d rows, %d bytes (source=%s)",
            ref_name,
            stats["rows"],
            stats["size_bytes"],
            row_source_type,
        )
        summary["materialized"].append(ref_name)

    return summary


# Credential-bearing statements the extractor may echo back. DuckDB puts the
# offending SQL in the message for a whole class of errors -- a Catalog error
# renders `LINE 1: <the statement>` verbatim -- and the Keboola path builds
# `ATTACH '<url>' AS kbc (TYPE keboola, TOKEN '<token>')`. That text reaches
# stderr, and `_record_extractor_crash` persists it to `sync_state`, where the
# admin UI renders it: a failure would move the storage token out of the
# process's stdout and into the app-state database. Redact the literal that
# follows a credential keyword before anything is stored.
# The keyword may be part of a larger identifier (`BEARER_TOKEN`,
# `storage_token`), so match any word CONTAINING it rather than the bare word.
_SECRET_LITERAL_RE = re.compile(
    r"(?i)([\w-]*(?:token|secret|password|passwd|pwd|apikey|api[_-]key|bearer)[\w-]*)"
    r"(\s*[:=]?\s*)('[^']*'|\"[^\"]*\"|[^\s,()]+)"
)

#: Cap the stored detail: an error is a UI cell, not a log sink, and a
#: multi-kilobyte message would be written once per attempted table.
_MAX_ERROR_DETAIL = 500


def _redact_secrets(text: str) -> str:
    """Blank out credential literals in a message bound for `sync_state`."""
    return _SECRET_LITERAL_RE.sub(r"\1\2[REDACTED]", text or "")[:_MAX_ERROR_DETAIL]


def _record_extractor_crash(*, table_configs: list, returncode: int, stderr: str) -> None:
    """Persist an error state for every table a DEAD extractor run attempted.

    The per-table ``set_error`` path fires only when the subprocess printed a
    parseable stats line. A credential failure kills the extractor at startup,
    so nothing is parsed and nothing is recorded -- and every admin surface
    that reports sync health reads ``sync_state``: the registry's error
    column, the source card's failing cell, and ``_resolve_sync_failures``,
    which feeds the ``/admin`` Needs-fixing zone. Without this the only copy
    of the cause was the server process's stdout, so the UI showed a green
    "Sync started" and then, indefinitely, "Never synced" with no error
    anywhere.

    Deliberately best-effort: this runs ON the failure path, and a second
    exception here would turn a reportable sync failure into a 500.
    """
    tail = (stderr or "").strip().splitlines()
    detail = _redact_secrets(tail[-1].strip()) if tail else ""
    message = (
        f"extractor failed (exit {returncode}): {detail}"
        if detail
        else f"extractor failed (exit {returncode}) -- see server logs for the cause"
    )
    try:
        state = sync_state_repo()
        registry_by_name = {r["name"]: r for r in table_registry_repo().list_all()}
        for tc in table_configs or []:
            name = tc.get("name") or tc.get("id")
            if not name:
                continue
            crash_key, crash_kind = resolve_sync_state_key_and_kind(name, registry_by_name.get(name))
            state.set_error(crash_key, message, key_kind=crash_kind)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not record extractor crash in sync_state: %s", exc)


class SyncCancelled(Exception):
    pass


_CANCEL_POLL_SEC = 1.0
_TERMINATE_GRACE_SEC = 10
_KILL_GRACE_SEC = 5


def _raise_if_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is None or not cancel_event.is_set():
        return
    from app.switches import switch_value

    if switch_value("data_sync_cancel"):
        raise SyncCancelled("data sync cancelled by an admin")


def _communicate_unless_cancelled(
    proc: subprocess.Popen,
    timeout_sec: float,
    cancel_event: threading.Event | None,
) -> tuple[str, str]:
    if cancel_event is None:
        return proc.communicate(timeout=timeout_sec)
    deadline = time.monotonic() + timeout_sec
    while True:
        _raise_if_cancelled(cancel_event)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(proc.args, timeout_sec)
        try:
            return proc.communicate(timeout=min(remaining, _CANCEL_POLL_SEC))
        except subprocess.TimeoutExpired:
            continue


def _terminate_process_group(proc: subprocess.Popen) -> None:
    import signal

    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.communicate(timeout=_TERMINATE_GRACE_SEC)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.communicate(timeout=_KILL_GRACE_SEC)
        except subprocess.TimeoutExpired:
            pass


def _discard_cancelled_extraction(env: dict) -> None:
    import tempfile

    from connectors.keboola.extractor import discard_unpublished_build
    from connectors.keboola.storage_api import get_temp_root, scratch_max_age_seconds, sweep_orphaned_scratch
    from src.parquet_publish import sweep_orphaned_publish_temps

    repo_root = Path(__file__).parent.parent.parent
    extract_dir = repo_root / Path(env.get("DATA_DIR", "./data")) / "extracts" / "keboola"
    try:
        discard_unpublished_build(str(extract_dir))
    except Exception:
        logger.exception("could not remove the unpublished extract build of a cancelled sync in %s", extract_dir)
    try:
        sweep_orphaned_scratch(root=get_temp_root() or tempfile.gettempdir())
    except Exception:
        logger.exception("could not sweep the scratch directories of a cancelled sync")
    try:
        sweep_orphaned_publish_temps(extract_dir, staged_max_age_seconds=scratch_max_age_seconds())
    except Exception:
        logger.exception("could not sweep the parquet publish temps of a cancelled sync in %s", extract_dir)


def _invoke_keboola_extractor_subprocess(
    table_configs: list[dict],
    env: dict,
    collected_errors: list[dict],
    synced_table_names: set,
    merge: bool = False,
    cancel_event: threading.Event | None = None,
    scratch_peaks: dict[str, int] | None = None,
) -> None:
    """Run the Keboola extractor subprocess once for ``table_configs``
    against ``env`` (must carry ``KEBOOLA_STACK_URL`` + ``KEBOOLA_STORAGE_
    TOKEN`` — see ``_resolve_keboola_credentials``). Mutates
    ``collected_errors`` / ``synced_table_names`` in place.

    ``merge=False`` keeps the historical semantics: ``extractor.run()``
    rebuilds ``extract.duckdb`` from scratch, which is also the implicit
    prune for deleted/renamed registry rows. ``merge=True`` makes ``run()``
    seed its temp build from the current extract and replace only its own
    tables. ``_run_sync`` reserves ``merge=False`` for the first credential
    group of a pass that covers the WHOLE Keboola local surface
    (``_covers_every_local_row``); every later group, and every group of a
    scoped pass, merges. Both halves of that are load-bearing:

    * across credential groups — without merge, each group's atomic
      tmp-then-move swap clobbered the previous group's output and only the
      LAST connection's tables survived the pass;
    * across a scoped pass — without merge, a ``tables=[...]`` trigger or a
      cadence-filtered tick rebuilt the extract from its own subset and
      deleted the ``_meta`` rows + inner views of every sibling, whose
      master views then 400 on read until the next full sweep.

    Extracted out of ``_run_sync`` (#B2) so the per-``connection_id`` group
    dispatch there can call this once per credential group instead of
    duplicating the subprocess plumbing per group — a UI-created Keboola
    connection was previously invisible here: this pass always used the
    single global env pair (``KEBOOLA_STACK_URL``/``KEBOOLA_STORAGE_
    TOKEN``), even for a ``local``/``remote`` row attributed to a
    different, non-default connection (wrong-project extraction on a
    multi-connection instance, or a silent no-op on a fresh one).
    """
    import json as _json
    import sys as _sys

    # v26: incremental + partitioned strategies need last_sync from
    # sync_state to compute changedSince. The subprocess MUST NOT
    # reopen system.duckdb (parent holds the lock — see contract at
    # the top of this function), so the parent reads watermarks
    # here and injects them into each table_config under the key
    # `__last_sync__`. extractor.run() picks them up via
    # _read_last_sync's first-check-config-then-fall-back pattern.
    ws_repo = sync_state_repo()
    for tc in table_configs:
        if tc.get("sync_strategy") in ("incremental", "partitioned"):
            # #2606: through the shared resolver, not a raw id probe. This
            # is the incremental WATERMARK, so a row belonging to an
            # unregistered table whose NAME equals this table's id would not
            # merely display wrong — it would move `changedSince` forward and
            # silently skip rows. The resolver also restores the name
            # fallback the raw probe never had, so a legacy name-keyed row is
            # this table's watermark again (the same id-then-name order
            # `filter_due_tables` already uses).
            state = fetch_sync_state_row_for_registry_row(tc, ws_repo.get_table_state)
            if state and state.get("status") != "error":
                ls = state.get("last_sync")
                if ls is not None:
                    tc["__last_sync__"] = ls

    # Serialize configs — strip non-serializable fields
    serializable = []
    for tc in table_configs:
        serializable.append(
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in tc.items() if v is not None}
        )

    # Run extractor subprocess with table configs via stdin
    # Subprocess does NOT open system.duckdb — no lock conflict
    cmd = [
        _sys.executable,
        "-c",
        """
import json, sys, os, logging, signal, traceback
from pathlib import Path

# Subprocess inherits no logging config — without basicConfig, Python's
# lastResort handler only surfaces WARNING+ to stderr and INFO-level
# extraction progress from connectors.keboola.extractor.run() is silently
# dropped. capture_output=True in the parent then swallows the rest.
# Devin BUG_0002 on PR #136 review.
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

# Convert SIGTERM into a controlled SystemExit so the ProcessPoolExecutor
# `with` block in connectors.keboola.extractor.run() runs its __exit__
# (shutdown/wait_for_workers) before this process dies. Without this,
# SIGTERM kills the parent abruptly, leaving the OS to clean up the pool
# children — but each worker holds an open Keboola Storage export job
# whose lifetime is tied to the HTTP poll loop, and those leak until the
# Keboola side TTLs them out. The parent extractor calls this from
# app.api.sync._run_sync after `subprocess.Popen(start_new_session=True)`
# + `os.killpg(SIGTERM)` on timeout.
def _exit_on_sigterm(signum, frame):
    sys.exit(143)
signal.signal(signal.SIGTERM, _exit_on_sigterm)

configs = json.load(sys.stdin)
url = os.environ.get("KEBOOLA_STACK_URL", "")
token = os.environ.get("KEBOOLA_STORAGE_TOKEN", "")

if not url or not token:
    print("ERROR: Missing KEBOOLA_STACK_URL or KEBOOLA_STORAGE_TOKEN", file=sys.stderr)
    sys.exit(1)

from connectors.keboola.extractor import run, compute_exit_code
data_dir = Path(os.environ.get("DATA_DIR", "./data"))
# `--merge` (per-connection group 2..N of one sync pass): seed the temp
# build from the current extract.duckdb instead of rebuilding from
# scratch, so this group's swap does not clobber the previous group's
# tables. See app.api.sync._invoke_keboola_extractor_subprocess.
merge = "--merge" in sys.argv
export_full_refresh = "--export-full-refresh" in sys.argv

def _leave(code):
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)

try:
    result = run(
        str(data_dir / "extracts" / "keboola"),
        configs,
        url,
        token,
        merge=merge,
        export_full_refresh=export_full_refresh,
    )
except SystemExit as exc:
    _leave(exc.code if isinstance(exc.code, int) else 1)
except Exception:
    traceback.print_exc()
    _leave(1)
print(json.dumps(result))
# Issue #81 Group B: surface partial-failure as exit 2 so the API
# caller can distinguish "every table failed" from "9/10 succeeded".
_leave(compute_exit_code(result, len(configs)))
""",
    ]
    if merge:
        cmd.append("--merge")
    from app.switches import switch_value

    if switch_value("keboola_export_full_refresh"):
        cmd.append("--export-full-refresh")

    _raise_if_cancelled(cancel_event)
    print(f"[SYNC] Starting extractor subprocess for {len(table_configs)} tables", file=_sys.stderr, flush=True)

    # Run in a new process group (start_new_session=True) so a
    # timeout can take down the whole tree — the extractor itself
    # plus any ProcessPoolExecutor workers it spawned for parallel
    # legacy-fallback. Without this, plain `subprocess.run` on
    # timeout SIGKILLs only the immediate child; the pool workers
    # are reparented to PID 1 and continue holding open Keboola
    # Storage export jobs, blocking the next sync cycle's
    # connectivity to those same job IDs.
    extractor_timeout = int(os.environ.get("AGNES_EXTRACTOR_TIMEOUT_SEC", "3600"))
    import tempfile

    with tempfile.TemporaryFile("w+") as configs_file:
        _json.dump(serializable, configs_file)
        configs_file.seek(0)
        proc = subprocess.Popen(
            cmd,
            stdin=configs_file,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            cwd=str(Path(__file__).parent.parent.parent),
            start_new_session=True,
        )
    try:
        stdout, stderr = _communicate_unless_cancelled(proc, extractor_timeout, cancel_event)
        result = subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
    except SyncCancelled:
        _terminate_process_group(proc)
        _discard_cancelled_extraction(env)
        print("[SYNC] Extractor cancelled by an admin — process group killed", file=_sys.stderr, flush=True)
        raise
    except subprocess.TimeoutExpired:
        _terminate_process_group(proc)
        # Catch the timeout LOCALLY so the materialized BQ pass and
        # orchestrator rebuild below still fire — pre-fix the timeout
        # propagated to the outer except handler and skipped the rest
        # of `_run_sync` (Devin BUG_0001 on PR #148 commit 2219255).
        print(
            f"[SYNC] Extractor timed out after {extractor_timeout}s — process "
            "group killed; continuing to materialized pass + orchestrator rebuild",
            file=_sys.stderr,
            flush=True,
        )
        result = None
        # Record the timeout so the per-table webhook alert fires —
        # this LOCAL catch (the common timeout path) sets result=None
        # and skips the exit-code error collection below, so without
        # this append a clean materialized pass + rebuild would leave
        # collected_errors empty and the operator never learns the
        # extractor stalled (#397, #648 review).
        collected_errors.append(
            {
                "table": "(keboola extractor)",
                "error": f"extractor timed out after {extractor_timeout}s — process group killed",
            }
        )

    if result is not None:
        if result.stdout:
            print(f"[SYNC] Extractor stdout: {result.stdout.strip()[-500:]}", file=_sys.stderr, flush=True)
        if result.stderr:
            print(f"[SYNC] Extractor stderr: {result.stderr[-500:]}", file=_sys.stderr, flush=True)

        # #754 — recover the subprocess's per-table stats (it can't
        # write system.duckdb itself; the parent holds that lock for
        # the duration of the sync) and persist real failures via
        # sync_state.set_error so `GET /api/admin/registry` /
        # `agnes admin list-tables` can explain a "N total, 0 synced"
        # run instead of an operator having to trawl container logs
        # for the 500-char stdout tail above.
        extractor_stats = _parse_extractor_stats(result.stdout)
        extractor_table_errors = (extractor_stats or {}).get("errors") or []
        if scratch_peaks is not None:
            scratch_peaks.update((extractor_stats or {}).get("scratch_peak_bytes") or {})
        if extractor_table_errors:
            err_state = sync_state_repo()
            # One registry read for this batch of errors, not one
            # per entry — mirrors the same fix in
            # src.orchestrator._update_sync_state.
            err_registry_by_name = {r["name"]: r for r in table_registry_repo().list_all()}
            for entry in extractor_table_errors:
                tname = entry.get("table")
                terror = entry.get("error")
                if tname and terror:
                    # B1: resolve to the registry id (see
                    # `src.sync_state_key`) so this error lands under
                    # the same key `_update_sync_state` will use for
                    # this table on the next successful rebuild.
                    err_key, err_kind = resolve_sync_state_key_and_kind(tname, err_registry_by_name.get(tname))
                    err_state.set_error(err_key, terror, key_kind=err_kind)
                    collected_errors.append({"table": tname, "error": terror})

        # Issue #81 Group B: three exit codes. 0 = full success,
        # 1 = full failure, 2 = partial. Partial is a data-quality
        # alert, not a crash — the orchestrator's per-table _meta
        # machinery already captured which tables succeeded; we just
        # need to log loudly so operator alerting can pick it up.
        if result.returncode == 0:
            print("[SYNC] Extractor OK", file=_sys.stderr, flush=True)
        elif result.returncode == 2:
            print(
                "[SYNC] Extractor PARTIAL FAILURE (exit 2) — some tables "
                "succeeded, some failed; see stderr for per-table errors. "
                "Successful tables will still be published by the orchestrator.",
                file=_sys.stderr,
                flush=True,
            )
            # Real per-table entries (just persisted above) are more
            # actionable than this placeholder — only fall back to it
            # when the stats line couldn't be recovered at all.
            if not extractor_table_errors:
                collected_errors.append(
                    {
                        "table": "(keboola extractor)",
                        "error": "partial failure (exit 2) — see server logs for per-table errors",
                    }
                )
                # Same blind spot as the exit-1 branch below: no stats line
                # was recovered, so without this nothing reaches sync_state
                # and the partial failure is invisible to every admin surface.
                _record_extractor_crash(
                    table_configs=table_configs,
                    returncode=result.returncode,
                    stderr=result.stderr or "",
                )
        else:
            print(f"[SYNC] Extractor FAILED (exit {result.returncode})", file=_sys.stderr, flush=True)
            if not extractor_table_errors:
                collected_errors.append(
                    {
                        "table": "(keboola extractor)",
                        "error": f"extractor failed (exit {result.returncode}) — see server logs",
                    }
                )
                # …and record it where the ADMIN UI looks. `collected_errors`
                # only ever reached `notify_sync_failure`, which no-ops without
                # an alert webhook, so a run that died before printing stats
                # left every surface reporting "Never synced" and nothing
                # wrong. Every table this run attempted gets the cause.
                _record_extractor_crash(
                    table_configs=table_configs,
                    returncode=result.returncode,
                    stderr=result.stderr or "",
                )

        # Record which of THIS run's attempted tables actually landed
        # data, for notify_sync_completed below. "Attempted minus
        # recovered errors" over-claims in two ways, so both are
        # excluded here — an analyst-facing "N table(s) refreshed"
        # must never count a table this run did not write:
        #
        #  - Only `local` rows land parquet through this extractor.
        #    A `tables=[…]` operator trigger reads registry rows
        #    directly (`repo.get`), so table_configs can also carry
        #    `materialized` rows — which the extractor `continue`s
        #    over without recording anything, because
        #    `_run_materialized_pass` owns them and contributes its
        #    own positively-accounted names below (and may itself
        #    have skipped the row on its due/in_flight check) — and
        #    `remote` rows, which only get a view over the source:
        #    no data is downloaded, and `agnes pull` skips them.
        #  - Exit 2 means SOME table failed. When the stats line
        #    couldn't be parsed there is no per-table error list to
        #    subtract (that's the fallback branch above), so we know
        #    a failure happened but not whose — claim none rather
        #    than announce the failures as refreshes. Exit 0 carries
        #    no failures by construction (`compute_exit_code`), so
        #    it needs no such evidence.
        _stats_recovered = result.returncode == 0 or bool(extractor_table_errors)
        if result.returncode in (0, 2) and _stats_recovered:
            _failed_names = {e.get("table") for e in extractor_table_errors}
            for _tc in table_configs:
                _name = _tc.get("name")
                if not _name or (_tc.get("query_mode") or "local") != "local":
                    continue
                if _name not in _failed_names:
                    synced_table_names.add(_name)


def _registry_row_key(row: dict) -> str:
    """Stable identity for a ``table_registry`` row.

    ``id`` is the primary key and what ``POST /api/sync/trigger`` bodies carry,
    so it is the identity that matters when asking "does this pass cover every
    row of the source?". ``name`` is the fallback for a row shape that predates
    id-keying (auto-discovered rows where ``id != name``), and only ever used
    when ``id`` is absent — never as a second key for the same row, which would
    make a set comparison against it under-count.
    """
    return str(row.get("id") or row.get("name") or "")


def _is_keboola_row(row: dict) -> bool:
    """Is this registry row owned by the Keboola connector?

    A missing / empty ``source_type`` reads as Keboola: Keboola was the only
    connector when the column was added, so legacy rows predate it. Both the
    "which rows may reach the Keboola extractor" filter and the prune-coverage
    surface go through here, so they cannot disagree about a legacy row —
    counting it on one side only would let a pass omitting it still read as
    covering the surface, and the prune would delete it.
    """
    return (row.get("source_type") or "keboola") == "keboola"


def _keboola_extract_surface(registry_rows: list) -> list:
    """The Keboola rows whose ``_meta`` entry and inner view live in
    ``extracts/keboola/extract.duckdb`` because ``extractor.run()`` put them
    there — i.e. everything the from-scratch rebuild would drop.

    ``local`` and ``remote`` both qualify: ``run()`` writes a parquet-backed
    view for the first and a ``kbc``-extension view plus the ``_remote_attach``
    row for the second, and a rebuild takes out either. ``materialized`` rows
    do not: ``run()`` skips them, their ``_meta`` row comes from
    ``_persist_materialized_inner_view``, and the orchestrator's
    filesystem-fallback recreates their master view from the parquet when the
    row goes missing — the one query_mode with a recovery path.
    """
    return [r for r in registry_rows if _is_keboola_row(r) and (r.get("query_mode") or "local") in ("local", "remote")]


def _drop_unchanged_keboola_rows(table_configs: list, state_repo) -> list[dict]:
    """Remove from ``table_configs`` (in place) every due Keboola ``local``
    row whose ``sync_schedule`` requests the ``on_change`` refresh mode AND
    whose Storage table has not changed since its parquet was extracted, and
    return one skip record per removed row.

    This is a PER-TABLE opt-in, not a global switch: a table's
    ``sync_schedule`` decides whether ``daily 03:00`` means "download at
    03:00" (the default, ``always``/``scheduled`` — extracted whenever due,
    unconditionally, exactly as before this check existed) or "check Storage
    at 03:00 and download only if it changed" (``sync_schedule='on_change'``).
    See :func:`src.scheduler.classify_schedule`. With ``on_change`` a sweep
    asks Storage first — one bucket listing per connection per tick — and
    downloads only what moved, which is what makes a short schedule
    affordable. The rule and its fail-open cases live in
    ``connectors.keboola.change_detection``; this is the plumbing: resolve
    each connection's credential, read the extract's ``_meta.extracted_at``,
    and exclude rows whose last sync errored (their parquet may be stale or
    missing whatever Storage says).

    Only the bare sweep calls this. A ``tables=[...]`` trigger is an operator
    saying "sync these now" and bypasses it, the same way it bypasses
    ``filter_due_tables``. ``remote`` rows have nothing to download and
    ``materialized`` rows never reach the extractor, so both pass through
    untouched. Removing a row here leaves the pass scoped, so the extractor
    runs with ``merge=True`` and the skipped rows keep their ``_meta`` row,
    inner view and parquet exactly as a not-due sibling does.

    Never raises: any failure logs and returns ``[]`` with the list intact.
    """
    from src.scheduler import classify_schedule

    candidates = [
        tc
        for tc in table_configs
        if _is_keboola_row(tc)
        and (tc.get("query_mode") or "local") == "local"
        and tc.get("bucket")
        and classify_schedule(tc.get("sync_schedule")) == "on_change"
    ]
    if not candidates:
        return []

    try:
        from connectors.keboola.change_detection import (
            fetch_upstream_change_times,
            keboola_table_id,
            local_data_present,
            read_extracted_at,
            read_extraction_fingerprints,
            record_change_checks,
            resolve_connection_identity,
            select_unchanged,
        )
        from connectors.keboola.extract_init import group_keboola_rows_by_connection
        from connectors.keboola.storage_api import KeboolaStorageClient

        extract_dir = Path(_get_data_dir()) / "extracts" / "keboola"
        extracted_at = read_extracted_at(extract_dir / "extract.duckdb")
        if not extracted_at:
            return []
        # What each table on disk was extracted WITH. `table_registry` has no
        # updated_at, so this record is the only way to notice that an admin
        # changed a filter or the strategy while Storage stood still.
        fingerprints = read_extraction_fingerprints(extract_dir)
        if not fingerprints:
            return []

        failed_names: set[str] = set()
        disk_guard_on = disk_guard.enabled()
        for tc in candidates:
            state = fetch_sync_state_row_for_registry_row(tc, state_repo.get_table_state)
            held_for_disk = disk_guard_on and disk_guard.is_waiting(state)
            if state and (state.get("status") == "error" or held_for_disk) and tc.get("name"):
                failed_names.add(tc["name"])

        skipped: list[dict] = []
        checked_at_iso = datetime.now(UTC).isoformat()
        for conn_id, group in group_keboola_rows_by_connection(candidates).items():
            try:
                url, token = _resolve_keboola_credentials(conn_id)
            except _KeboolaCredentialError:
                # The extractor dispatch below reports this per table; here it
                # only means nothing in the group can be proven unchanged.
                continue
            client = KeboolaStorageClient(url=url, token=token)
            # Which stack + project this credential reaches TODAY. The row
            # only names a connection; if that connection was repointed, the
            # recorded fingerprint (bound to the old identity) will not
            # match and the table is re-extracted. No identity → no skip.
            identity = resolve_connection_identity(client.verify_token, url)
            if identity is None:
                continue
            # Only a bucket Storage actually answered for gets its rows
            # stamped "checked": the listing stops at the first failure and
            # a row in an unlisted bucket was observed by nobody.
            listed_buckets: set[str] = set()
            upstream = fetch_upstream_change_times(
                client.list_tables, [tc["bucket"] for tc in group], listed_buckets=listed_buckets
            )
            group_skipped = select_unchanged(
                group,
                upstream,
                extracted_at,
                failed_names,
                data_present=lambda name: local_data_present(extract_dir, name),
                fingerprints=fingerprints,
                connection_identity=identity,
            )
            skipped.extend(group_skipped)
            skipped_names = {s["table"] for s in group_skipped}
            checks = {}
            for tc in group:
                name = tc.get("name")
                if not name or tc.get("bucket") not in listed_buckets:
                    continue

                times = upstream.get(keboola_table_id(tc) or "")
                checks[name] = {
                    "checked_at": checked_at_iso,
                    "upstream_changed_at": times.newest.isoformat() if times and times.newest else None,
                    "outcome": "skipped" if name in skipped_names else None,
                }
            record_change_checks(extract_dir, checks)
    except Exception:
        logger.exception("keboola change detection failed — extracting every due table")
        return []

    if skipped:
        # Remove by registry identity (`_registry_row_key`, the same key the
        # prune-coverage check uses), never by name: `name` is not unique in
        # storage, and a foreign row sharing one must stay in the pass.
        skipped_keys = {str(s.get("row_id") or s["table"]) for s in skipped}
        table_configs[:] = [tc for tc in table_configs if _registry_row_key(tc) not in skipped_keys]
        logger.info(
            "Keboola extract: %d due table(s) unchanged upstream since their last extraction — skipped: %s",
            len(skipped),
            ", ".join(sorted(s["table"] for s in skipped)),
        )
    return skipped


class _KeboolaMaterializedChangeCheck:
    """The ``on_change`` gate for Keboola MATERIALIZED rows in
    :func:`_run_materialized_pass` — the materialized twin of
    :func:`_drop_unchanged_keboola_rows`, which only ever sees the rows the
    extractor subprocess is about to receive. Without it an ``on_change``
    materialized row (the wizard's default *Whole table* registration) passed
    ``is_table_due`` on every sweep and was re-exported every cycle.

    Same rule, same sidecar (``extracts/keboola/change_detection.json``):
    skip when Storage's newest stamp is older than the last export by
    :data:`~connectors.keboola.change_detection.SKIP_SAFETY_MARGIN`, the
    parquet is still on disk, and the recorded fingerprint (bound to the
    connection's stack + project) matches the row as it stands. The export
    time is the START of the last export, recorded in the sidecar by
    :meth:`record_extracted` — not ``sync_state.last_sync``, which is stamped
    when the export FINISHES: an import landing mid-export is newer than the
    snapshot but older than that finish stamp, and comparing against it would
    skip the stale parquet for good. A row with no recorded start (never
    exported through this gate) is materialized. Storage is asked once per
    bucket per pass; a bucket whose listing failed is neither skipped nor
    stamped as checked. Fail-open throughout: any error means
    "materialize"."""

    def __init__(self, kb_output_dir: Path) -> None:
        self._data_dir = kb_output_dir
        self._extract_dir = kb_output_dir.parent
        self._checked_at_iso = datetime.now(UTC).isoformat()
        # Per connection_id: the resolved identity (None = could not
        # resolve), the upstream stamps seen so far, the buckets asked for
        # and the buckets Storage actually answered for.
        self._identity: dict = {}
        self._upstream: dict = {}
        self._attempted: dict = {}
        self._listed: dict = {}
        # The sidecar (`read_table_status`), read once per pass and again
        # after an export re-stamps it.
        self._status: dict[str, dict] | None = None

    @staticmethod
    def _is_on_change(row: dict) -> bool:
        from src.scheduler import classify_schedule

        return classify_schedule(row.get("sync_schedule")) == "on_change"

    def _identity_for(self, conn_id, client, url: str | None) -> str | None:
        if conn_id not in self._identity:
            from connectors.keboola.change_detection import resolve_connection_identity

            self._identity[conn_id] = resolve_connection_identity(client.verify_token, url) if url else None
        return self._identity[conn_id]

    def _upstream_for(self, conn_id, client, bucket: str) -> tuple[dict, bool]:
        """``(upstream stamps for the connection, whether `bucket` was listed)``."""
        from connectors.keboola.change_detection import fetch_upstream_change_times

        upstream = self._upstream.setdefault(conn_id, {})
        attempted = self._attempted.setdefault(conn_id, set())
        listed = self._listed.setdefault(conn_id, set())
        if bucket not in attempted:
            attempted.add(bucket)
            upstream.update(fetch_upstream_change_times(client.list_tables, [bucket], listed_buckets=listed))
        return upstream, bucket in listed

    def unchanged(self, row: dict, state_row: dict, client, url: str | None) -> dict | None:
        """The skip record for ``row`` when Storage proves it unchanged since
        its last export, else ``None`` (materialize). Stamps the check in the
        sidecar when the row's bucket was listed."""
        name = row.get("name")
        bucket = row.get("bucket")
        if not name or not bucket or not self._is_on_change(row):
            return None
        try:
            from connectors.keboola.change_detection import (
                _as_utc,
                keboola_table_id,
                read_table_status,
                record_change_checks,
                select_unchanged,
            )

            if self._status is None:
                self._status = read_table_status(self._extract_dir)
            exported_at = _as_utc((self._status.get(name) or {}).get("extracted_at"))
            if exported_at is None:
                return None
            failed_names = {name} if (state_row or {}).get("status") == "error" else set()
            fingerprints = {n: e["fp"] for n, e in self._status.items()}
            conn_id = row.get("connection_id")
            identity = self._identity_for(conn_id, client, url)
            if identity is None:
                return None
            upstream, listed = self._upstream_for(conn_id, client, bucket)
            if not listed:
                return None
            skipped = select_unchanged(
                [row],
                upstream,
                {name: exported_at},
                failed_names,
                data_present=lambda n: (self._data_dir / f"{n}.parquet").exists(),
                fingerprints=fingerprints,
                connection_identity=identity,
            )
            times = upstream.get(keboola_table_id(row) or "")
            record_change_checks(
                self._extract_dir,
                {
                    name: {
                        "checked_at": self._checked_at_iso,
                        "upstream_changed_at": times.newest.isoformat() if times and times.newest else None,
                        "outcome": "skipped" if skipped else None,
                    }
                },
            )
            return skipped[0] if skipped else None
        except Exception:
            logger.exception("keboola change detection (materialized) failed for %s — materializing", name)
            return None

    def record_extracted(self, row: dict, client, url: str | None, started_at: datetime) -> None:
        """After a successful export of an ``on_change`` row: record the
        fingerprint and the export's START time the next sweep's check
        compares against."""
        if not self._is_on_change(row):
            return
        try:
            from connectors.keboola.change_detection import write_extraction_fingerprints

            identity = self._identity_for(row.get("connection_id"), client, url)
            if identity is None:
                return
            write_extraction_fingerprints(
                self._extract_dir,
                [row],
                connection_identity=identity,
                extracted_at=started_at,
            )
            self._status = None  # re-read lazily on the next check
        except Exception:
            logger.exception("keboola change detection (materialized): recording %s failed", row.get("name"))


def _keboola_connection_identity(url: str, token: str) -> str | None:
    """Stack + project behind ONE concrete credential pair, for binding
    change-detection records (``connectors.keboola.change_detection``). Taken
    at dispatch from the exact pair a subprocess gets, so what is recorded is
    what produced the parquet. ``None`` (no pair, or verify failed) means
    "record nothing for this group". Never raises."""
    if not (url and token):
        return None
    try:
        from connectors.keboola.change_detection import resolve_connection_identity
        from connectors.keboola.storage_api import KeboolaStorageClient

        return resolve_connection_identity(KeboolaStorageClient(url=url, token=token).verify_token, url)
    except Exception:
        logger.exception("keboola change detection: resolving the connection identity failed")
        return None


def _record_keboola_extraction_fingerprints(
    table_configs: list,
    synced_table_names: set,
    group_identities: dict,
) -> None:
    """After the extractor ran, record what each Keboola ``local`` table it
    produced was extracted WITH (``connectors.keboola.change_detection``), so
    the next sweep's skip check can tell a filter or strategy edit from
    "nothing changed". Only the rows the pass counted as synced — a failed
    table keeps its old record and is re-extracted next tick.

    ``group_identities`` maps ``connection_id`` → the identity captured at
    dispatch (:func:`_keboola_connection_identity`) for the credential that
    group was actually extracted with. It is deliberately NOT re-resolved
    here: a connection rotated between extraction and this call would
    otherwise certify the old project's bytes as the new project's. A group
    with no identity records nothing. Never raises.
    """
    rows = [
        tc
        for tc in table_configs
        if _is_keboola_row(tc) and (tc.get("query_mode") or "local") == "local" and tc.get("name") in synced_table_names
    ]
    if not rows:
        return
    try:
        from connectors.keboola.change_detection import write_extraction_fingerprints
        from connectors.keboola.extract_init import group_keboola_rows_by_connection

        extract_dir = Path(_get_data_dir()) / "extracts" / "keboola"
        for conn_id, group in group_keboola_rows_by_connection(rows).items():
            identity = group_identities.get(conn_id)
            if identity is None:
                continue
            write_extraction_fingerprints(extract_dir, group, connection_identity=identity)
    except Exception:
        logger.exception("keboola change detection: recording extraction fingerprints failed")


def _prune_keboola_extraction_fingerprints(registry_rows: list) -> None:
    """Drop change-detection records for tables the registry no longer has
    as Keboola ``local`` or ``materialized`` rows (unregistered, renamed,
    flipped to ``remote``), so the derived-state file tracks the registry
    instead of growing forever. Materialized rows are live too: the
    materialized pass records their fingerprint in the same sidecar
    (`_KeboolaMaterializedChangeCheck`), and pruning it here — later in the
    same sweep — would force a re-export on every cycle. Never raises."""
    try:
        from connectors.keboola.change_detection import prune_extraction_fingerprints

        live = {
            str(r["name"])
            for r in registry_rows
            if r.get("name") and _is_keboola_row(r) and (r.get("query_mode") or "local") in ("local", "materialized")
        }
        prune_extraction_fingerprints(Path(_get_data_dir()) / "extracts" / "keboola", live)
    except Exception:
        logger.exception("keboola change detection: pruning extraction fingerprints failed")


def _pass_covers_surface(table_configs: list, surface_rows: list) -> bool:
    """Does this pass carry every row in ``surface_rows``?

    ``connectors.keboola.extractor.run(merge=False)`` rebuilds the source's
    ``extract.duckdb`` from scratch, which is what makes deleted / renamed
    registry rows disappear — and what makes a SCOPED pass destructive, since
    every row it does not carry loses its ``_meta`` entry and inner view too.
    So the prune is gated on this predicate rather than on which code path
    produced ``table_configs``: whatever narrowed the pass (a ``tables=[...]``
    trigger body, a ``sync_schedule`` cadence filter, a future filter nobody
    has written yet), a pass that cannot account for the whole surface merges
    instead.

    Returns False for an empty surface: there is nothing to prune, and the
    extract may still hold ``_meta`` rows a materialize pass registered, which
    are worth keeping.
    """
    surface = {_registry_row_key(r) for r in surface_rows}
    if not surface:
        return False
    return surface <= {_registry_row_key(tc) for tc in table_configs}


def _run_sync(
    tables: list[str] | None = None,
    source_type_filter: str | None = None,
    result_sink: dict | None = None,
    cancel_event: threading.Event | None = None,
) -> bool | None:
    """Run extractor as subprocess + orchestrator rebuild.

    Reads table configs from DuckDB (in main process which has the shared
    connection), passes them as JSON via stdin to the extractor subprocess.
    This avoids DuckDB lock conflicts — subprocess never opens system.duckdb.

    ``source_type_filter`` (POST /api/sync/trigger?source=…) restricts the
    rebuild to a single registered source:

      - the local-mode list is selected with ``list_local(source_type_filter)``
        so only matching rows reach the extractor subprocess;
      - the Keboola extractor subprocess (which only knows how to extract
        Keboola rows) is skipped entirely unless the filter is None or
        ``"keboola"``;
      - the materialized pass receives the same filter so only matching
        ``source_type`` rows are rebuilt.

    The orchestrator rebuild always runs — it re-ATTACHes whatever
    ``extract.duckdb`` files exist on disk and never rewrites the ones it
    reads, so a scoped rebuild leaves the other source's extract untouched.

    Singleton: only one invocation runs at a time per process (see
    `_sync_lock` module-level docstring for the wave-2B update to this
    guard's role).

    Returns:
        ``True`` if the sync ran to completion with no fatal exception and
        no *transient* per-table failure recorded in ``collected_errors``
        (entries stamped ``permanent: True`` — upstream object deleted, see
        ``_is_permanent_upstream_error`` — do not fail the run: retrying
        cannot heal them, and they stay visible via per-table ``sync_state``
        errors + the operator notifier); ``False`` if a fatal exception was
        caught (subprocess timeout or otherwise) OR any transient per-table
        failure was recorded; ``None`` if this call short-circuited because
        another ``_run_sync`` already held ``_sync_lock`` in this same
        process (a no-op, not a failure — the in-flight run produces its
        own outcome).

        This function used to swallow every failure internally (log +
        best-effort webhook notify) and return nothing — fine for the old
        `BackgroundTasks` path, which had no result to report anywhere, but
        dishonest for the wave-2B `data-refresh` job path: without a real
        return value, ``app.worker.kinds._run_data_refresh`` could never
        tell the worker a sync failed, so the job always finalized
        ``'done'`` even on a fatal or partial failure (review carry-over,
        wave-2B W2B-4/7). ``_run_data_refresh`` raises ``RuntimeError`` when
        this returns ``False`` so the job's failure/retry semantics apply;
        it treats ``None`` the same as ``True`` (no-op, not a failure).

    ``result_sink`` (#1620, observability): when given a dict, this call
    populates it (in the ``finally`` below, so every return path except
    the immediate lock-contention no-op above fills it in) with
    ``{"materialized": <_run_materialized_pass summary or None if that
    pass never ran/blew up>, "errors": [...], "synced_tables": [...]}``.
    Does NOT change the True/False/None return contract above — existing
    callers that ignore this kwarg see no behavior change.
    ``app.worker.kinds._run_data_refresh`` passes one through so the
    per-table skip/error detail (previously visible only in server logs)
    surfaces via ``GET /api/jobs/{id}``'s stored ``payload_json["result"]``
    (``JobsRepository.complete(..., result=...)``).
    """
    import sys as _sys

    if not _sync_lock.acquire(blocking=False):
        print(
            "[SYNC] another sync is already in flight — skipping",
            file=_sys.stderr,
            flush=True,
        )
        return None

    disk_waiting_before = disk_guard_alert.waiting_before_pass()

    # Accumulates per-table failures across the sync (materialized pass +
    # extractor) so both the per-table operator alert below and the fatal-path
    # alert in the outer `except` can report the same context.
    collected_errors: list[dict] = []

    # Names of tables THIS run actually attempted-and-succeeded syncing
    # (extractor-driven local tables minus any per-table failure, plus
    # materialized rows the pass reports as `materialized`). Used to narrow
    # the orchestrator's full rebuild result down to "what changed this
    # tick" for `notify_sync_completed` (#412 review: the rebuild result
    # covers every table from every prior sync too, not just this run's —
    # passing it straight through spammed a "tables refreshed" notification
    # on every scheduler tick even when nothing was due).
    synced_table_names: set = set()
    scratch_peaks: dict[str, int] = {}

    # `_run_materialized_pass`'s summary (#1620) — surfaced via
    # `result_sink` below. Stays None if the pass never ran or blew up
    # before returning (see the `except Exception` around the call).
    mat_summary_result: dict | None = None

    # Due Keboola local rows the bare sweep left out because Storage reported
    # nothing newer than their parquet (`_drop_unchanged_keboola_rows`).
    # Surfaced via `result_sink["skipped_unchanged"]` so the job result says
    # the sweep ran and found nothing to download, rather than looking like a
    # tick where nothing was due.
    skipped_unchanged: list[dict] = []
    waiting_for_disk: list[str] = []
    any_local_due = False

    try:
        from app.instance_config import get_data_source_type
        from src.db import get_system_db

        source_type = get_data_source_type()
        # Partial-rebuild scoping: when an explicit `?source=` filter is set,
        # it overrides the instance's configured source_type for row
        # selection (a dual-source deployment can ask to rebuild only BQ or
        # only Keboola). Falls back to the instance source_type for the
        # default full sweep.
        effective_source_type = source_type_filter or source_type
        data_dir = _get_data_dir()

        try:
            from connectors.keboola.storage_api import sweep_orphaned_scratch

            sweep_orphaned_scratch()
        except Exception as _sweep_exc:  # pragma: no cover - defensive
            print(
                f"[SYNC] orphaned-scratch sweep skipped: {_sweep_exc}",
                file=_sys.stderr,
                flush=True,
            )

        try:
            from connectors.keboola.storage_api import scratch_max_age_seconds
            from src.parquet_publish import sweep_orphaned_publish_temps

            sweep_orphaned_publish_temps(
                Path(data_dir) / "extracts",
                staged_max_age_seconds=scratch_max_age_seconds(),
            )
        except Exception as _sweep_exc:
            print(
                f"[SYNC] orphaned publish-temp sweep skipped: {_sweep_exc}",
                file=_sys.stderr,
                flush=True,
            )

        # Read table configs in main process (has shared DuckDB connection)
        # Track whether the REGISTRY (not the post-filter/post-lookup list)
        # was empty. Auto-discovery must only fire on a truly empty
        # registry — computed from the WHOLE registry (`list_all()`) in
        # BOTH branches below, never from the caller-supplied subset.
        # If the schedule filter returned [] because nothing was due, or a
        # scoped `tables=[...]` id no longer exists in the registry (e.g. it
        # was deleted between queuing and running), re-discovering would
        # bypass the schedule / re-register the entire source project even
        # though the registry is populated. (Devin BUG_0001 on ebb8cc9;
        # #1253 hardened the `tables` branch the same way.)
        repo = table_registry_repo()
        registry_rows = repo.list_all()
        registry_has_tables = bool(registry_rows)
        if tables:
            # Manual operator override — bypass schedule filter entirely
            # so an admin saying "sync these specific tables now" wins.
            all_configs = [repo.get(t) for t in tables]
            table_configs = [c for c in all_configs if c is not None]
        else:
            # Scope by the EXPLICIT `?source=` filter only — not by
            # `effective_source_type`, which folds in the instance's
            # `data_source.type`. That knob names the instance's primary
            # connector; it is not a statement about what the registry holds.
            # A deployment provisioned as one kind and later given tables from
            # another — say a CSV/local instance whose registry has since
            # acquired Keboola local rows behind a named source_connection —
            # selected `list_local("local")` == [] on every cadence tick, so
            # its Keboola tables were never re-extracted and only an explicit
            # `?source=keboola` trigger ever refreshed them. The materialized
            # pass below already passes `source_type=source_type_filter` — a
            # bare sweep materializes every source's rows — so this is the two
            # halves of one pass agreeing, not a new policy.
            table_configs = repo.list_local(source_type_filter) if source_type_filter else repo.list_local()
            # #2624: `list_local()` only ever returns `query_mode='local'`
            # rows, so a Keboola `remote` (live) row never reached this pass
            # at all — the extractor subprocess below only knows how to
            # (re)create a row's `_meta` entry and view from what it is
            # handed, so an unreached remote row's `kbc*` view and
            # `_remote_attach` row were never (re)created by the bare sweep,
            # only by an explicit `{tables: [...]}` trigger. Unlike a
            # Databricks/Snowflake remote row (served live at query time by
            # the warehouse path, independent of any local extract), a
            # Keboola remote row's `kbc*` view IS its only query path, so it
            # needs the same periodic refresh a local row gets — a bucket or
            # table renamed/dropped upstream must still be able to update or
            # remove the view. Folded in here (rather than a separate pass)
            # so the existing per-connection grouping / due-check / merge
            # logic below treats a remote row exactly like a local one.
            if source_type_filter in (None, "keboola"):
                _already_covered = {_registry_row_key(tc) for tc in table_configs}
                for _row in registry_rows:
                    if (
                        _is_keboola_row(_row)
                        and (_row.get("query_mode") or "local") == "remote"
                        and _registry_row_key(_row) not in _already_covered
                    ):
                        table_configs.append(_row)
            # Without this filter, every scheduler tick would re-sync
            # every table regardless of its sync_schedule cadence,
            # making the field a no-op at trigger time. Tables with
            # no schedule pass through unchanged (opt-in feature).
            state_repo = sync_state_repo()
            table_configs = filter_due_tables(table_configs, state_repo)
            # Custom connectors run whenever any local row is DUE — decided
            # before the change check below, or an instance whose Keboola
            # tables sit unchanged for days would never run them.
            any_local_due = any((tc.get("query_mode") or "local") == "local" for tc in table_configs)
            # Due is not the same as changed: ask Storage before downloading.
            skipped_unchanged = _drop_unchanged_keboola_rows(table_configs, state_repo)

        if not table_configs:
            # Auto-discover tables on first sync when registry is empty.
            # `not registry_has_tables` is the load-bearing guard — without
            # it, "filter excluded everything" looks identical to "registry
            # empty" and we'd re-discover + re-sync every tick regardless of
            # sync_schedule.
            if not os.environ.get("KEBOOLA_STORAGE_TOKEN"):
                try:
                    from app.datasource_secrets import datasource_secret as _ds

                    _kbc_token_available = bool(_ds("KEBOOLA_STORAGE_TOKEN"))
                except Exception:
                    _kbc_token_available = False
            else:
                _kbc_token_available = True
            if not registry_has_tables and source_type == "keboola" and _kbc_token_available:
                logger.info("No tables registered — running auto-discovery from Keboola")
                try:
                    from app.api.admin import _discover_and_register_tables
                    from src.repositories import use_pg

                    # _discover_and_register_tables routes through the repository
                    # factory and ignores ``conn``; on Postgres pass None so the
                    # system DuckDB is never opened (forbidden invariant).
                    auto_conn = None if use_pg() else get_system_db()
                    try:
                        result = _discover_and_register_tables(auto_conn, "auto-discovery")
                        logger.info("Auto-discovered %d tables, skipped %d", result["registered"], result["skipped"])
                    finally:
                        if auto_conn is not None:
                            auto_conn.close()
                    # Re-read table configs after auto-registration
                    table_configs = table_registry_repo().list_local(effective_source_type)
                except Exception as e:
                    logger.warning("Auto-discovery failed: %s", e)

        disk_budget = _begin_disk_guard_pass()
        if disk_budget is not None:
            waiting_for_disk.extend(_hold_keboola_rows_for_disk(table_configs, sync_state_repo(), disk_budget))

        # CRITICAL: don't early-return when local-mode tables are empty.
        # `list_local("bigquery")` is always empty on BQ-only deployments
        # (BQ rows are always remote or materialized, never local), so an
        # early return would prevent the materialized pass AND the
        # orchestrator rebuild from ever firing on a BQ-only instance.
        # Devin BUG_0002 on PR #148 commit 2fa44f2. Just flag whether the
        # Keboola subprocess + custom-connectors should run; everything
        # below (materialized pass, orchestrator rebuild, profiler) runs
        # unconditionally so a registry with materialized rows but no
        # local rows still publishes them.
        # The extractor subprocess below only knows how to extract Keboola
        # rows (it runs `connectors.keboola.extractor`). A partial rebuild
        # scoped to a non-Keboola source must never invoke it — otherwise a
        # `?source=bigquery` trigger would rewrite the Keboola extract.duckdb
        # via the subprocess and the rebuild would not be isolated.
        keboola_extract_in_scope = source_type_filter in (None, "keboola")
        # The subprocess runs `connectors.keboola.extractor`, which knows only
        # how to extract Keboola rows, so hand it only those. A bare sweep now
        # spans every source (above), and `tables=[...]` can name any row at
        # all, so without this filter a pass could carry a foreign local row
        # into the Keboola extractor — and, worse, spawn the extractor for a
        # pass with no Keboola rows in it, whose rebuild would empty
        # extracts/keboola/extract.duckdb outright.
        keboola_configs = [tc for tc in table_configs if _is_keboola_row(tc)]
        run_extractor_subprocess = bool(keboola_configs) and keboola_extract_in_scope
        # Independent of the Keboola predicate — see the custom-connector block
        # below for why.
        #
        # Devin review on #2624/#2711 (BUG_..._0003): `table_configs` can now
        # carry `query_mode='remote'` Keboola rows too (folded in above), and
        # `bool(table_configs)` doesn't distinguish those from `local` ones —
        # a pass with only a due remote row (no local row at all) used to
        # launch every mounted custom connector for nothing. The gate is
        # explicitly "any LOCAL row", per the comment at this block's other
        # use below — never widen it back to "any row".
        run_custom_connectors = any_local_due or any(
            (tc.get("query_mode") or "local") == "local" for tc in table_configs
        )
        if not run_extractor_subprocess:
            logger.info(
                "No local-mode tables to sync for source_type=%s "
                "(filter=%s) — skipping extractor subprocess; materialized "
                "pass + orchestrator rebuild still run.",
                effective_source_type,
                source_type_filter,
            )

        env = {**os.environ}
        if not env.get("KEBOOLA_STORAGE_TOKEN"):
            from app.datasource_secrets import datasource_secret

            _vt = datasource_secret("KEBOOLA_STORAGE_TOKEN")
            if _vt:
                env["KEBOOLA_STORAGE_TOKEN"] = _vt

        if run_extractor_subprocess:
            # Group by connection_id — a row with no connection_id keeps
            # today's global-env behavior (one call, below); a row
            # attributed to a named connection gets its OWN subprocess
            # call against THAT connection's resolved credential (#B2).
            # Never fall back to the global env pair for a connection-
            # attributed row: on a multi-connection instance the global
            # pair belongs to a DIFFERENT project, and using it would
            # silently extract the wrong data rather than fail loudly.
            # Shared with `connectors.keboola.extract_init.rebuild_from_
            # registry` (the synchronous at-registration rebuild) so the two
            # dispatch paths can never disagree about grouping or ordering.
            from connectors.keboola.extract_init import group_keboola_rows_by_connection

            _by_connection = group_keboola_rows_by_connection(keboola_configs)

            # Every group writes the SAME extracts/keboola/extract.duckdb,
            # and extractor.run()'s default mode rebuilds it from scratch
            # (temp build + atomic move). So: the FIRST invocation of the
            # pass may run fresh — keeping the whole-pass implicit-prune
            # semantics — and every later group passes merge=True so it
            # adds its own tables to the file instead of clobbering the
            # previous group's. Order the global (None) group first: with
            # remote rows on several stacks, the `kbc` `_remote_attach`
            # alias is first-writer-wins and must stay with the global
            # stack, whose token_env is the one the orchestrator can
            # resolve at re-ATTACH time.
            #
            # "May", because the implicit prune is only CORRECT for a pass that
            # accounts for the whole surface the rebuild would drop. A scoped
            # pass — `tables=[...]` from POST /api/sync/trigger, or a schedule
            # filter that left only some rows due — rebuilds the file from just
            # its own tables, so every other table's `_meta` row and inner view
            # is deleted and the orchestrator then drops their master views.
            # Reads against them 400 with "Table with name X does not exist"
            # until the next full sweep, and nothing recovers them in between:
            # the orchestrator's filesystem-fallback only revives
            # `query_mode='materialized'` rows, never `local` or `remote` ones,
            # even though a local row's parquet is still on disk. A single
            # re-sync of one table is enough to take down every other table of
            # the source, which is how this was found.
            #
            # So prove coverage before pruning, and merge when it cannot be
            # proven. On a source carrying `remote` rows that means the prune
            # effectively stops firing: a bare sweep selects local rows only
            # (`list_local`), so it never accounts for the remote half of the
            # surface. That is the intended trade — deleted / renamed rows
            # keeping their views until something covers the whole surface
            # beats a scoped sync deleting live tables.
            _keboola_surface = _keboola_extract_surface(registry_rows)
            _covers_keboola_surface = _pass_covers_surface(keboola_configs, _keboola_surface)
            if not _covers_keboola_surface:
                logger.info(
                    "Keboola extract: pass carries %d of the %d local/remote rows the extract "
                    "owns — merging into the existing extract.duckdb instead of rebuilding it, "
                    "so the rows it does not carry keep their master views.",
                    len(keboola_configs),
                    len(_keboola_surface),
                )

            # The connection identity (stack + project) each group is extracted
            # THROUGH, taken from the exact credential handed to its
            # subprocess — never re-resolved afterwards, because a secret
            # rotated between extraction and recording would otherwise bind
            # the old project's parquet to the new project's identity.
            _group_identities: dict[str | None, str | None] = {}

            _first_group = True
            for _conn_id in sorted(_by_connection, key=lambda c: (c is not None, c or "")):
                _group_configs = _by_connection[_conn_id]
                if _conn_id is None:
                    _group_identities[None] = _keboola_connection_identity(
                        env.get("KEBOOLA_STACK_URL", ""), env.get("KEBOOLA_STORAGE_TOKEN", "")
                    )
                    _invoke_keboola_extractor_subprocess(
                        _group_configs,
                        env,
                        collected_errors,
                        synced_table_names,
                        merge=not (_first_group and _covers_keboola_surface),
                        cancel_event=cancel_event,
                        scratch_peaks=scratch_peaks,
                    )
                    _first_group = False
                    continue
                try:
                    _sc_url, _sc_token = _resolve_keboola_credentials(_conn_id)
                except _KeboolaCredentialError:
                    err_state = sync_state_repo()
                    for _tc in _group_configs:
                        _tname = _tc.get("name")
                        if _tname:
                            # B1: `_tc` is the registry row, so resolve the
                            # canonical id-first sync_state key directly.
                            _err_key, _err_kind = resolve_sync_state_key_and_kind(_tname, _tc)
                            err_state.set_error(_err_key, "missing_connection_token", key_kind=_err_kind)
                            collected_errors.append({"table": _tname, "error": "missing_connection_token"})
                    continue
                _group_identities[_conn_id] = _keboola_connection_identity(_sc_url, _sc_token)
                _group_env = {**env, "KEBOOLA_STACK_URL": _sc_url, "KEBOOLA_STORAGE_TOKEN": _sc_token}
                _invoke_keboola_extractor_subprocess(
                    _group_configs,
                    _group_env,
                    collected_errors,
                    synced_table_names,
                    merge=not (_first_group and _covers_keboola_surface),
                    cancel_event=cancel_event,
                    scratch_peaks=scratch_peaks,
                )
                _first_group = False

            _record_keboola_extraction_fingerprints(keboola_configs, synced_table_names, _group_identities)

        # Whether or not anything was extracted this pass, records for tables
        # the registry no longer holds as Keboola local rows can never match
        # again — drop them so the file tracks the registry.
        if keboola_extract_in_scope:
            _prune_keboola_extraction_fingerprints(registry_rows)

        # Run custom connectors (Tier A: local mount) — only when there were
        # local-mode tables to drive the extractor. Custom connectors currently
        # piggyback on the same env as the Keboola extractor.
        #
        # Gated on the pass having ANY local row, not on the Keboola predicate:
        # a deployment whose only local rows come from a mounted custom
        # connector has no Keboola rows at all, so hanging this off
        # `run_extractor_subprocess` would stop its connectors running.
        _raise_if_cancelled(cancel_event)
        if run_custom_connectors:
            connectors_dir = Path(
                os.environ.get("CONNECTORS_DIR", str(Path(__file__).parent.parent.parent / "connectors" / "custom"))
            )
            if connectors_dir.exists():
                for connector_dir in sorted(connectors_dir.iterdir()):
                    _raise_if_cancelled(cancel_event)
                    if not connector_dir.is_dir():
                        continue
                    extractor = connector_dir / "extractor.py"
                    if not extractor.exists():
                        continue
                    logger.info("Running custom connector: %s", connector_dir.name)
                    try:
                        custom_result = subprocess.run(
                            [_sys.executable, str(extractor)],
                            env=env,
                            capture_output=True,
                            text=True,
                            timeout=600,
                            cwd=str(Path(__file__).parent.parent.parent),
                        )
                        if custom_result.returncode != 0:
                            logger.error(
                                "Custom connector %s failed: %s", connector_dir.name, custom_result.stderr[-500:]
                            )
                            # Symmetry with the Keboola extractor exit-code
                            # path — a failed custom connector must also reach
                            # the webhook alert, not just stderr (#648 review).
                            collected_errors.append(
                                {
                                    "table": f"(custom connector: {connector_dir.name})",
                                    "error": f"connector failed (exit {custom_result.returncode}) — see server logs",
                                }
                            )
                        else:
                            logger.info("Custom connector %s completed", connector_dir.name)
                    except subprocess.TimeoutExpired:
                        logger.error("Custom connector %s timed out", connector_dir.name)
                        collected_errors.append(
                            {
                                "table": f"(custom connector: {connector_dir.name})",
                                "error": "connector timed out after 600s",
                            }
                        )

        # Materialized SQL pass — runs admin-registered SQL through the
        # source's DuckDB extension (BQ via BqAccess, Keboola via
        # KeboolaAccess) and writes parquet for due rows. _run_materialized_pass
        # itself dispatches by source_type, so we always run it regardless of
        # which (or both) source types have a `project` / `stack_url` set —
        # Keboola-only instances would otherwise silently skip Keboola
        # materialized rows just because no BQ project is configured (Devin
        # finding 2026-05-01: BUG_pr-review-job-3fbd31c9_0001). The BQ
        # branch inside _run_materialized_pass uses a per-row try/except so
        # the sentinel BqAccess (not_configured) raises a typed error that
        # gets recorded against that row only — no cascade.
        _raise_if_cancelled(cancel_event)
        try:
            from connectors.bigquery.access import get_bq_access
            from src.db import get_system_db as _get_system_db
            from src.repositories import use_pg

            bq_access = get_bq_access()  # sentinel if no BQ project; OK
            # _run_materialized_pass routes through the repository factory and
            # ignores ``conn``; on Postgres pass None so the system DuckDB is
            # never opened (forbidden invariant).
            mat_conn = None if use_pg() else _get_system_db()
            try:
                mat_summary = _run_materialized_pass(
                    mat_conn,
                    bq_access,
                    tables=tables,
                    source_type=source_type_filter,
                    cancel_event=cancel_event,
                )
            finally:
                if mat_conn is not None:
                    mat_conn.close()
            mat_summary_result = mat_summary
            skipped_unchanged.extend(mat_summary.get("skipped_unchanged") or [])
            skipped_count = len(mat_summary["skipped"])
            in_flight_count = sum(1 for s in mat_summary["skipped"] if s.get("reason") == "in_flight")
            print(
                f"[SYNC] Materialized SQL: {len(mat_summary['materialized'])} ok, "
                f"{skipped_count} skipped (in_flight={in_flight_count}), "
                f"{len(mat_summary['errors'])} errors",
                file=_sys.stderr,
                flush=True,
            )
            for err in mat_summary["errors"]:
                print(
                    f"[SYNC]   {err['table']}: {err['error']}",
                    file=_sys.stderr,
                    flush=True,
                )
            # Carry the per-table failures forward for the operator alert
            # (fired after this block, and also surfaced if a later fatal
            # error hits the outer except).
            collected_errors.extend(mat_summary["errors"])
            # `materialized` already lists only the rows this pass wrote
            # successfully this tick — feed straight into the "what did THIS
            # run actually sync" set for notify_sync_completed below.
            synced_table_names.update(mat_summary["materialized"])
        except SyncCancelled:
            raise
        except Exception as e:
            print(
                f"[SYNC] Materialized SQL pass FAILED: {e}",
                file=_sys.stderr,
                flush=True,
            )
            traceback.print_exc()
            # The whole materialized pass blowing up is itself a per-table-ish
            # failure operators should hear about; record it so the alert below
            # (and the fatal-path alert) include it.
            collected_errors.append({"table": "(materialized pass)", "error": str(e)})

        _raise_if_cancelled(cancel_event)
        # Rebuild master views (reads extract.duckdb files, no write conflict)
        from src.orchestrator import SyncOrchestrator

        orch = SyncOrchestrator()
        if disk_guard.enabled():
            orch.sync_state_skip_keys = _waiting_keys_not_released(registry_rows, synced_table_names)
        views = orch.rebuild()
        _record_extractor_scratch_peaks(registry_rows, scratch_peaks)
        print(
            f"[SYNC] Orchestrator rebuild: {{{', '.join(f'{k}: {len(v)}' for k, v in views.items())}}}",
            file=_sys.stderr,
            flush=True,
        )
        # A source directory whose name fails identifier validation is
        # skipped by the orchestrator's scan (see InvalidSourceNameError's
        # docstring) — it never appears in `views` above, which otherwise
        # would look like a clean run. Feed it into the same per-run
        # operator alert every other per-table/per-pass sync failure uses.
        # getattr: several tests substitute a minimal orchestrator stub that
        # only implements rebuild() — treat "no attribute" the same as "no
        # errors" rather than requiring every stub to grow the field.
        rejected_sources = getattr(orch, "last_rebuild_errors", None)
        if rejected_sources:
            print(
                f"[SYNC] Orchestrator rebuild rejected {len(rejected_sources)} source(s): {rejected_sources}",
                file=_sys.stderr,
                flush=True,
            )
            for rejected_source, reason in rejected_sources.items():
                collected_errors.append({"table": f"(source: {rejected_source})", "error": reason})

        _raise_if_cancelled(cancel_event)

        # Auto-profile synced tables (best-effort, don't fail sync on profile error).
        #
        # Each profile runs in a fresh Python subprocess (``src._profiler_worker``)
        # so all DuckDB allocator state — including the anon mmap arenas that
        # ``profile_table`` accumulates per call — is reliably reclaimed by the
        # OS on subprocess exit. Pre-subprocess, running this loop in-process
        # against ~30 tables would drift the resident set up by ~100-300 MiB
        # per iteration (Python's malloc keeps freed arenas, libc keeps the
        # heap), eventually tripping the cgroup OOM around 4 GiB even though
        # each individual ``profile_table`` cleaned up its DuckDB session
        # correctly. See PR notes for the empirical traces.
        #
        # The parent still owns the repository ``save(...)`` write so the
        # system.duckdb lock semantics stay single-writer: the worker
        # returns the profile dict, the parent persists it.
        try:
            from src._profiler_worker import run_profiler_worker
            from src._subprocess_runner import SubprocessJobError

            data_dir = Path(os.environ.get("DATA_DIR", "./data"))
            extracts_dir = data_dir / "extracts"

            profiles = profile_repo()
            profiled = 0
            for source_name, table_names in views.items():
                for table_name in table_names[:10]:  # Limit per sync
                    _raise_if_cancelled(cancel_event)
                    pq_path = extracts_dir / source_name / "data" / f"{table_name}.parquet"
                    if not pq_path.exists():
                        continue
                    try:
                        profile = run_profiler_worker(table_name, table_name, str(pq_path), timeout_sec=600)
                        profiles.save(table_name, profile)
                        profiled += 1
                    except SubprocessJobError as pe:
                        # Worker-side failure — log subprocess stderr tail
                        # to surface the actual traceback to operators.
                        print(
                            f"[SYNC] Profile {table_name}: {pe}\n  stderr tail: {pe.stderr[-500:]}",
                            file=_sys.stderr,
                            flush=True,
                        )
                    except Exception as pe:
                        print(f"[SYNC] Profile {table_name}: {pe}", file=_sys.stderr, flush=True)
            print(f"[SYNC] Profiled {profiled} tables", file=_sys.stderr, flush=True)
        except SyncCancelled:
            raise
        except Exception as e:
            print(f"[SYNC] Profiler skipped: {e}", file=_sys.stderr, flush=True)

        _raise_if_cancelled(cancel_event)

        # Operator alert on per-table sync errors (non-fatal). Fired at the
        # END of the try — AFTER the orchestrator rebuild — not mid-flow:
        # if a later step (rebuild) raises, the fatal handler below sends a
        # single combined alert (failed_tables=collected_errors, fatal=e)
        # instead of this firing first and the fatal path firing a second,
        # overlapping POST for the same run (#648 review). Best-effort:
        # notify_sync_failure no-ops without a webhook and never raises.
        if collected_errors:
            try:
                from app.services.sync_notifier import notify_sync_failure

                notify_sync_failure(failed_tables=collected_errors, fatal=None)
            except Exception:
                logger.exception("sync-failure notifier raised on per-table path")

        # Analyst desktop notification (#412: `agnes watch`) — fired here,
        # AFTER the error accounting above, not right after the rebuild: the
        # payload carries the run's outcome, so a run with per-table
        # failures that still rebuilt views announces status="partial" +
        # the error count instead of an unqualified success. (If the
        # rebuild itself raises, control jumps to the fatal handler and no
        # completed event fires at all.) Best-effort: notify_sync_completed
        # never raises on its own, but wrap anyway — same "second line of
        # defence" pattern as notify_sync_failure above.
        #
        # `views` is the orchestrator's FULL rebuild result — every table of
        # every source that has ever synced, not just this run's. Passing it
        # straight through fired a "tables refreshed" notification on every
        # scheduler tick, even ones where `filter_due_tables` selected
        # nothing and the rebuild just re-attached the same unchanged
        # extracts (review finding: notification spam). Narrow it down to
        # `synced_table_names` — the tables THIS run actually attempted and
        # landed — so a tick that synced nothing sends nothing.
        synced_views = {
            source_name: [t for t in table_names if t in synced_table_names]
            for source_name, table_names in views.items()
        }
        synced_views = {k: v for k, v in synced_views.items() if v}
        try:
            from app.services.sync_notifier import notify_sync_completed

            notify_sync_completed(synced_views, error_count=len(collected_errors))
        except Exception:
            logger.exception("sync-completed notifier raised")

        # Honest outcome for the `data-refresh` job path (see docstring):
        # only *transient* per-table failures flip the run to False (job
        # 'failed', retry engages). Entries stamped `permanent: True`
        # (upstream object gone — see _is_permanent_upstream_error) are
        # excluded: retrying can never heal them, so failing the job would
        # keep it red forever and mask real failures from monitoring. They
        # stay visible via sync_state per-table errors + the operator
        # notifier above.
        transient_errors = [e for e in collected_errors if not e.get("permanent")]
        if collected_errors and not transient_errors:
            logger.warning(
                "sync completed with %d permanently-failing table(s) (upstream "
                "object gone): %s — not failing the data-refresh job; re-point "
                "or unregister these registry rows",
                len(collected_errors),
                ", ".join(str(e.get("table")) for e in collected_errors),
            )
        return not transient_errors

    except SyncCancelled:
        print("[SYNC] cancelled by an admin — remaining steps skipped", file=_sys.stderr, flush=True)
        raise
    except subprocess.TimeoutExpired as e:
        _raise_if_cancelled(cancel_event)
        # Outer-handler fallback for any subprocess.run call site (e.g.
        # custom-connectors below) that didn't already catch its own
        # TimeoutExpired. Concrete timeout value isn't available here —
        # log generically.
        print("[SYNC] Extractor subprocess timed out", file=_sys.stderr, flush=True)
        # A swallowed timeout is exactly the silent failure this feature
        # exists to surface — alert operators, same best-effort wrapping as
        # the generic-exception path below (#397, #648 review).
        try:
            from app.services.sync_notifier import notify_sync_failure

            notify_sync_failure(failed_tables=collected_errors, fatal=e)
        except Exception:
            logger.exception("sync-failure notifier raised on timeout path")
        return False
    except Exception as e:
        _raise_if_cancelled(cancel_event)
        print(f"[SYNC] FAILED: {e}", file=_sys.stderr, flush=True)
        traceback.print_exc()
        # Operator alert on the fatal path. Best-effort: notify_sync_failure
        # never raises, but wrap anyway so an import-time issue can't mask the
        # original failure or leave _sync_lock held.
        try:
            from app.services.sync_notifier import notify_sync_failure

            notify_sync_failure(failed_tables=collected_errors, fatal=e)
        except Exception:
            logger.exception("sync-failure notifier raised on fatal path")
        return False
    finally:
        # #1620: fills in `result_sink` (when the caller passed one) on
        # every path through the try above — success, per-table failure,
        # or the fatal-exception handlers — using whatever was collected
        # before things went wrong. Runs before `_sync_lock.release()`;
        # order between the two doesn't matter (`result_sink` is caller-
        # owned, not synchronized by the lock).
        if result_sink is not None:
            result_sink["materialized"] = mat_summary_result
            result_sink["errors"] = list(collected_errors)
            result_sink["synced_tables"] = sorted(synced_table_names)
            result_sink["skipped_unchanged"] = list(skipped_unchanged)
            waiting = waiting_for_disk + list((mat_summary_result or {}).get("waiting_for_disk") or [])
            if waiting:
                result_sink["waiting_for_disk"] = waiting
        _sync_lock.release()
        disk_guard_alert.after_pass(disk_waiting_before)


# ---- Manifest ----

# Three-plane wave 2-H, WS F, task WF-2 (signed-URL distribution) — see
# docs/superpowers/plans/2026-07-20-three-plane-wave2h-distribution.md.
# 15-minute presign TTL per the wave plan's non-negotiable design decisions
# ("TTL ≈ 15 min bounds leakage").
_SIGNED_URL_TTL_S = 900


def _resolve_signed_url_context() -> tuple[ObjectStore | None, dict]:
    """Resolve the object store + its (TTL-cached) mirror index ONCE per
    manifest build — never per-table.

    Returns ``(None, {})`` when signed-URL distribution is off (explicit
    ``distribution.signed_urls: off`` escape hatch) or no store is
    configured (``auto``/``on`` with nothing set up); callers then skip
    ``signed_url`` entirely, so an instance with no object store produces a
    byte-for-byte identical manifest to before this feature existed.

    The single :func:`~src.distribution.cached_mirror_index` call is the
    only store touch this makes — no per-table HEAD/GET — and it is itself
    fail-open (a store outage degrades to an empty index, never a manifest
    build failure), keeping the manifest p95 < 300ms budget intact even
    when the object store is slow or down.
    """
    if distribution_signed_urls_mode() == "off":
        return None, {}
    store = object_store()
    if store is None:
        return None, {}
    return store, cached_mirror_index(store)


def _apply_signed_url(
    entry: dict,
    table_id: str,
    *,
    query_mode: str,
    server_only: bool,
    store: ObjectStore | None,
    mirror_index: dict,
) -> None:
    """Mutate *entry* in place, adding ``signed_url`` / ``signed_url_expires_at``
    when — and only when — ALL of the following hold:

    - a store is configured and signed-URL distribution isn't off
      (*store* is ``None`` otherwise, per :func:`_resolve_signed_url_context`);
    - the table is downloadable (``query_mode`` != ``remote``, not
      ``server_only`` — remote tables have no server parquet at all, and
      server_only ones are deliberately not distributed);
    - the table is not one of the internal row-level-RBAC tables
      (``agnes_sessions`` / ``agnes_telemetry`` / ``agnes_audit`` — see
      ``connectors.internal.access.is_internal_table``). Access to those is
      scoped per-row via a WHERE clause applied at query time
      (``connectors/internal/access.py``); a signed URL would serve the
      *entire* parquet — every user's rows — bypassing that row filter.
      **This check is load-bearing, not defense-in-depth.** It was the
      latter only while internal tables were excluded from every packaging
      surface; they are package members now (the seeded ``agnes-usage``
      package), so a member row reaching a manifest builder is a normal
      state rather than an impossible one. ``_build_data_packages_section``
      filters them out of the typed section for the same reason — this
      guard is the second, independent line covering the flat ``tables``
      dict, and neither may be removed on the assumption that the other
      makes it unreachable;
    - the table_id is present in *mirror_index* with an md5 that matches
      this entry's own md5 exactly — an absent or stale mirror entry means
      the object either doesn't exist yet or is behind the latest sync, so
      the client must fall back to ``/api/data/{id}/download`` rather than
      get a presigned URL to the wrong (or missing) bytes.

    RBAC note: this is called only for entries already in the caller's
    accessible-table set (filtered upstream in ``_build_manifest_for_user``
    via ``get_accessible_tables``) — signed URLs are added to already-
    authorized entries, never widen access.
    """
    from connectors.internal.access import is_internal_table

    if store is None or server_only or query_mode == "remote" or is_internal_table(table_id):
        return
    md5 = entry.get("hash") or ""
    if not md5 or mirror_index.get(table_id) != md5:
        return
    entry["signed_url"] = store.presign_get(f"{table_id}.parquet", ttl_s=_SIGNED_URL_TTL_S)
    entry["signed_url_expires_at"] = (datetime.now(UTC) + timedelta(seconds=_SIGNED_URL_TTL_S)).isoformat()


def _compute_manifest_policy_fingerprint(reg: dict, principal) -> "str | None":
    """The per-caller policy fingerprint for one manifest table entry
    (table access policies §3.4, §10.3; plan Task 18) — what a local
    ``agnes pull`` compares a snapshot's stored ``SnapshotMeta.
    policy_fingerprint`` against to detect that the policy (or the
    puller's own email / group membership) drifted since ``agnes snapshot
    create``/``refresh`` ran, and withhold that snapshot's view via the
    same ``snapshot_views_blocked`` mechanism #1129 already built for a
    de-authorized or newly-``server_only`` table.

    ``None`` whenever there's nothing to protect: no ``principal`` in hand
    (a direct caller of ``_table_manifest_entry`` with none to give — every
    such site keeps compiling and simply gets a null fingerprint, exactly
    as a non-policied table would), or no policy on the table (checked
    BEFORE touching ``src.access_policy`` so the overwhelmingly common
    non-policied table pays nothing extra building its manifest entry).
    ``policy_fingerprint`` itself returns ``None`` for the remaining case —
    the admin bypass (§12).

    Defensive: a manifest build must never fail FOR THE WHOLE CALLER
    because ONE table's fingerprint computation raised (an unresolvable
    principal shape — a co-drive ``SessionPrincipal`` reaching this via
    some future caller — or a registry race). The direct caller here
    (``_build_data_packages_section``) is itself wrapped by a coarse
    ``try/except`` in ``_build_manifest_for_user`` that would otherwise
    blank out the ENTIRE ``data_packages`` section — not just this one
    field — for that request.
    """
    if principal is None or not reg.get("access_policy_sql"):
        return None
    table_id = reg.get("id") or reg.get("name")
    if not table_id:
        return None

    from src.access_policy import policy_fingerprint

    try:
        return policy_fingerprint(table_id, principal)
    except Exception:
        logger.exception("access-policy fingerprint computation failed for table %r; manifest omits it", table_id)
        return None


def _table_manifest_entry(state: dict, reg: dict, *, principal=None, mode_resolver=None) -> dict:
    """Shape one ``sync_state`` row + registry metadata into the per-table
    manifest object used in ``data_packages[].tables`` and ``direct_tables``.

    Tolerant to empty ``state`` (table is registered but never synced) and
    empty ``reg`` (sync_state row outlives the registry — race on unregister).
    Both happen in real installs; the manifest is the read path so we must
    not blow up on a partially-consistent snapshot.

    ``principal`` (plan Task 18) is the caller this manifest is being built
    for — used ONLY to compute ``access_policy_fingerprint`` below.
    Optional, default ``None``, so every existing direct caller of this
    helper (tests, and any future caller with no principal in hand) keeps
    compiling unchanged and simply gets a ``None`` fingerprint.

    ``name`` prefers ``reg["name"]`` (B1: ``state["table_id"]`` is the
    registry ``id`` when a matching row existed at write time — see
    ``src.sync_state_key`` — not the on-disk parquet stem) so this field
    keeps meaning what every caller already treats it as: the flat parquet
    stem ``agnes pull`` downloads under (its own docstring: "the authorized
    table-name set is the union of every typed entry's `name` field — which
    equals the flat parquet stem"). Falls back to ``state["table_id"]`` for
    a sync_state row that outlived its registry row (no ``reg`` to read a
    name from).
    """
    name = reg.get("name") or state.get("table_id") or reg.get("id") or ""
    passthrough, withheld = _bigquery_passthrough_marks(reg, mode_resolver)
    entry = {
        "id": reg.get("id") or name,
        "name": name,
        "hash": state.get("hash", ""),
        "md5": state.get("hash", ""),
        "size_bytes": state.get("file_size_bytes", 0),
        "rows": state.get("rows", 0),
        "query_mode": reg.get("query_mode") or "local",
        # #607 — distribution flag. Listed in the manifest (catalog + RBAC)
        # but `agnes pull` skips its parquet download when true.
        "server_only": bool(reg.get("server_only")) or (passthrough and withheld),
        # Task 11 (§10 item 4) — disclosure marker, not an enforcement gate:
        # `agnes pull` reads this to name policied tables in a
        # `.claude/rules/` entry BEFORE an agent writes a query, the only
        # link in the disclosure chain that reaches an agent's context
        # ahead of the fact rather than after a response comes back.
        "access_policy": bool(reg.get("access_policy_sql")),
        # Task 18 (§3.4, §10.3) — the CURRENT, per-caller policy fingerprint.
        # See `_compute_manifest_policy_fingerprint` for the full contract.
        "access_policy_fingerprint": _compute_manifest_policy_fingerprint(reg, principal),
        "source_type": reg.get("source_type") or "",
        "updated": (state.get("last_sync").isoformat() if state.get("last_sync") else None),
    }
    # Per-partition manifest for partitioned tables (partitioned distribution).
    # Added ONLY when present so single-file entries stay byte-identical. The
    # whole-table ``hash`` above is the rollup of the sorted part hashes, so the
    # cheap "changed?" compare + object-store mirror keep working.
    if state.get("parts") is not None:
        entry["parts"] = state.get("parts")
    if passthrough:
        entry["source_passthrough"] = True
    elif withheld:
        entry["stored_withheld"] = True
    return entry


def _bigquery_passthrough_marks(reg: dict, mode_resolver=None) -> tuple[bool, bool]:
    if (reg.get("source_type") or "") != "bigquery":
        return False, False
    from src.source_access import modes
    from src.source_access.refusals import is_materialized_bigquery
    from src.source_access.stored_results import MATERIALIZED_FROM_PASSTHROUGH, materialized_verdict

    resolver = mode_resolver or modes.ModeResolver()
    if resolver.is_passthrough(reg):
        return True, is_materialized_bigquery(reg)
    verdict = materialized_verdict(reg, resolver=resolver)
    return verdict == MATERIALIZED_FROM_PASSTHROUGH, verdict is not None


def _build_data_packages_section(
    conn, user, registry_by_name: dict, states_by_table_id: dict, mode_resolver=None
) -> tuple[list, set, set]:
    """Build the ``data_packages`` array per Section 5.1 of the design.

    Returns ``(data_packages, packaged_table_ids, non_download_table_names)``:

    * ``packaged_table_ids`` — ``table_registry.id`` values surfaced via at
      least one package — used to subtract from ``direct_tables`` so a
      table belonging to a package doesn't double-render.
    * ``non_download_table_names`` — ``table_registry.name`` values (the key
      the flat ``tables`` manifest dict uses) belonging to a package that is
      granted-but-not-materialized for this user (auto-membership: the
      package is visible/authorized, per :meth:`StackResolver.stack`, but
      the user never subscribed to a local copy). The caller ORs this into
      the flat dict's ``server_only`` flag so ``agnes pull`` lists the table
      as authorized+queryable without fetching its parquet — the same
      listed-but-not-downloaded treatment ``server_only`` already gets
      (#607), reused here rather than inventing a second flag.

    Internal tables (``agnes_sessions`` / ``agnes_telemetry`` /
    ``agnes_audit``) are skipped. They became package members when the
    ``agnes-usage`` package was seeded, and this loop reads the junction
    DIRECTLY — filtered by neither ``get_accessible_tables`` nor
    ``sync_state`` — so without this skip they would ship as manifest rows
    with an empty hash and no parquet behind them, and ``agnes pull`` would
    try to materialize a file that exists only server-side and is row-filtered
    per caller. The package itself still surfaces (that is what carries the
    grant); only its internal members are withheld.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType
    from app.services.stack_resolver import StackResolver
    from connectors.internal.access import is_internal_table

    resolver = StackResolver(conn)
    stack_subject = user if isinstance(user, PRINCIPAL_TYPES) else user["id"]
    pkg_entries = resolver.stack(stack_subject, ResourceType.DATA_PACKAGE)
    if not pkg_entries:
        return [], set(), set()
    from app.auth.elevation import admin_reach
    from src.table_retirement import retired_table_ids

    retired = frozenset() if admin_reach(user, conn, rolling_out=True) else retired_table_ids()
    repo = data_packages_repo()
    packaged_table_ids: set = set()
    non_download_table_names: set = set()
    out: list = []
    for entry in pkg_entries:
        pkg = repo.get(entry.id)
        if not pkg:
            continue
        table_rows = repo.list_tables(entry.id)
        tables_payload: list = []
        total_size_bytes = 0
        for t in table_rows:
            if t["id"] in retired:
                continue
            if is_internal_table(t["id"]):
                # Not added to `packaged_table_ids` either: that set means
                # "surfaced via a package", and this one deliberately is not.
                continue
            packaged_table_ids.add(t["id"])
            # registry_by_name keys on name (unaffected by B1 — `t` is a
            # genuine data_packages junction row, not a sync_state lookup).
            # `states_by_table_id` keys on whatever a writer stored: the
            # registry id (B1, the common case going forward) or — for a
            # legacy/unmatched row — the name. The shared resolver tries both
            # in that order and refuses a hit the row's own `key_kind`
            # contradicts, so this entry can't pick up an unregistered
            # table's row whose NAME happens to equal this table's id (#2606).
            reg = registry_by_name.get(t["name"]) or {}
            state = sync_state_row_for_registry_row(t, states_by_table_id) or {}
            entry_obj = _table_manifest_entry(
                state, reg or {"id": t["id"]}, principal=user, mode_resolver=mode_resolver
            )
            if not entry.materialized:
                # Auto-membership: authorized + listed, but not downloaded
                # until the user subscribes (mirrors server_only semantics).
                entry_obj["server_only"] = True
                non_download_table_names.add(t["name"])
            tables_payload.append(entry_obj)
            total_size_bytes += int(entry_obj.get("size_bytes") or 0)
        out.append(
            {
                "id": pkg["id"],
                "slug": pkg["slug"],
                "name": pkg["name"],
                "icon": pkg.get("icon"),
                "color": pkg.get("color"),
                "description": pkg.get("description"),
                "requirement": entry.requirement,
                "tables": tables_payload,
                "total_size_bytes": total_size_bytes,
            }
        )
    return out, packaged_table_ids, non_download_table_names


def _build_knowledge_artifacts_section(user) -> list:
    """``knowledge_artifacts`` manifest array: K3 chunk artifacts + K4 digests.

    Two independent ``kind`` families share this one list (the seam K3 left
    open, ``src/knowledge_packaging.py`` module docstring): ``kind:"chunks"``
    per-corpus ``knowledge.duckdb`` artifacts, and ``kind:"digest"`` maintained
    digests (K4, #799). Each family has its own RBAC filter and its own
    "nothing built yet" empty case — a caller with digests but zero packaged
    corpora (or vice versa) must still see the family they DO have access to,
    so neither branch early-returns on the other's empty state. Both helpers
    always return a (possibly empty) list, so this key is ALWAYS present in
    the manifest — ``agnes pull`` gates its prune on key presence, mirroring
    the typed-sections gate.
    """
    return _chunk_artifact_entries(user) + _digest_entries(user)


def _chunk_artifact_entries(user) -> list:
    """Per-corpus knowledge.duckdb artifacts (K3, #798), collection-grant filtered.

    Reads ``DATA_DIR/knowledge/state.json`` (written by the packaging pass) and
    lists only corpora the caller may access — the same fail-closed filter as
    ``/api/collections``.
    """
    from app.api.collections import _accessible_corpus_ids
    from src.knowledge_packaging import SHAREPOINT_EXCLUDED_KEY, artifact_path, load_state, servable

    state = load_state()
    if not state:
        return []
    allowed = set(_accessible_corpus_ids(user))
    names = {c["id"]: c.get("name") for c in file_corpora_repo().list_all()}
    out = []
    for cid in sorted(state):
        excluded = bool(state[cid].get(SHAREPOINT_EXCLUDED_KEY))
        if cid not in allowed or not artifact_path(cid, excluded).exists() or not servable(state[cid]):
            continue
        entry = state[cid]
        out.append(
            {
                "kind": "chunks",
                "corpus_id": cid,
                "name": names.get(cid),
                "md5": entry.get("md5", ""),
                "size_bytes": entry.get("size_bytes", 0),
                "chunks": entry.get("chunks", 0),
                "built_at": entry.get("built_at"),
                "url": f"/api/knowledge/artifacts/{cid}/download",
            }
        )
    return out


def _digest_entries(user) -> list:
    """``kind:"digest"`` manifest entries (K4, #799), knowledge-digest-grant filtered.

    Frozen shape (see the K4 plan): ``{kind, id, slug, title, status,
    status_reason, generated_at, md5, url}``. ``md5`` is a change-detection
    token — not a byte-level integrity check of the downloaded content (the
    JSON body over TLS+PAT is the truth, the per-domain md5 posture,
    ``_build_memory_domains_section`` above) — computed over
    ``slug|status|status_reason|generated_at|output_md`` so it flips when
    EITHER content OR staleness changes: a digest going stale must re-fetch
    so the staleness banner reaches ``agnes pull``'s ``.claude/rules/`` copy.

    Digests with no ``output_md`` yet (``status='pending'``, never
    generated) are never listed — nothing to distribute. Sorted by slug.
    """
    from app.api.knowledge_search import _caller_can_read_digest
    from src.repositories import knowledge_digests_repo
    from src.sharepoint_access.manifest import readable_digests

    granted = [
        d
        for d in knowledge_digests_repo().list()
        if (d.get("output_md") or "").strip() and _caller_can_read_digest(user, d["id"])
    ]
    out = []
    for d in readable_digests(user, granted):
        output_md = d.get("output_md") or ""
        status = d.get("status") or "pending"
        status_reason = d.get("status_reason")
        generated_at = d.get("generated_at")
        generated_at_str = generated_at.isoformat() if generated_at else None
        token = f"{d['slug']}|{status}|{status_reason or ''}|{generated_at_str or ''}|{output_md}"
        out.append(
            {
                "kind": "digest",
                "id": d["id"],
                "slug": d["slug"],
                "title": d["title"],
                "status": status,
                "status_reason": status_reason,
                "generated_at": generated_at_str,
                "md5": hashlib.md5(token.encode()).hexdigest(),
                "url": f"/api/knowledge/digests/{d['id']}/content",
            }
        )
    return sorted(out, key=lambda e: e["slug"])


def _memory_items_domains_section(dom_entries, user) -> list:
    from src.corporate_memory.delivery import (
        audience_for,
        delivery_enabled,
        disputed_item_ids,
        domain_bundle_from,
        domain_bundle_md5,
    )
    from src.repositories import memory_items_repo

    audience = audience_for(user)
    repo = memory_domains_repo()
    active = memory_items_repo().list_active_for_delivery(reader=audience.reader) if delivery_enabled() else []
    disputed = disputed_item_ids() if active else frozenset()
    out: list = []
    for entry in dom_entries:
        dom = repo.get(entry.id)
        if not dom:
            continue
        body, items = domain_bundle_from(audience, dom, active, disputed)
        out.append(
            {
                "id": dom["id"],
                "slug": dom["slug"],
                "name": dom["name"],
                "icon": dom.get("icon"),
                "color": dom.get("color"),
                "description": dom.get("description"),
                "requirement": entry.requirement,
                "bundle_url": f"/api/memory/bundle?domain={dom['slug']}",
                "md5": domain_bundle_md5(body),
                "items_count": len(items),
                "required_count": 0,
            }
        )
    return out


def _build_memory_domains_section(conn, user) -> list:
    """Build the ``memory_domains`` array per Section 5.1.

    One entry per domain in the caller's stack. Each carries ``md5`` — the md5
    of the exact markdown ``GET /api/memory/bundle?domain=<slug>`` serves this
    caller — so ``agnes pull`` re-fetches exactly when the bundle changes.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType
    from app.services.stack_resolver import StackResolver

    resolver = StackResolver(conn)
    stack_subject = user if isinstance(user, PRINCIPAL_TYPES) else user["id"]
    dom_entries = resolver.stack(stack_subject, ResourceType.MEMORY_DOMAIN)
    if not dom_entries:
        return []
    return _memory_items_domains_section(dom_entries, user)


def _build_direct_tables_section(
    conn,
    user: dict,
    registry_by_name: dict,
    states_by_table_id: dict,
    packaged_table_ids: set,
) -> list:
    """Always returns ``[]`` — per-table grants no longer manifest for
    analysts.

    The unified-stack design routes all analyst access through data
    packages: admins manage RBAC by adding tables to a package and
    granting the package. Ad-hoc ``resource_grants(group, 'table', …)``
    rows that aren't wrapped in a package used to ship as
    ``direct_tables[]`` here (for backwards-compat with pre-unified
    CLIs); that BC is now dropped because it silently leaked
    individually-granted tables into ``agnes catalog`` and the
    user-facing manifest, contradicting the "stack is the unit of
    access" promise of the new design.

    The empty array is kept in the manifest payload (instead of
    omitting the key) so older CLIs that destructure
    ``manifest["direct_tables"]`` don't KeyError.
    """
    return []


def _build_manifest_for_user(conn, user: dict) -> dict:
    """Build manifest dict filtered by user's accessible tables.

    Joins ``sync_state`` with ``table_registry`` so each table entry exposes
    ``query_mode`` and ``source_type``. The CLI uses these to decide whether
    to download a parquet (local) or skip it (remote, e.g. BigQuery views).

    Defensive defaults: if a sync_state row has no matching registry entry
    (race / manual deletion), fall back to ``query_mode='local'`` and
    ``source_type=''`` so the manifest still serializes cleanly.

    v49: extended with ``data_packages`` / ``memory_domains`` /
    ``direct_tables`` arrays per Section 5.1 of the unified-stack design.
    Legacy ``tables`` dict stays in parallel for one release — older CLIs
    still parse it; newer clients prefer the typed sections.
    """
    sync_repo = sync_state_repo()
    table_repo = table_registry_repo()
    all_states = sync_repo.get_all_states()
    # B1: `sync_state.table_id` is the registry `id` when a matching row
    # existed at write time (`src.sync_state_key.resolve_sync_state_key`);
    # a legacy row a backfill hasn't reached yet, or one from a table with
    # no registry match at write time, is still keyed by name.
    #
    # #2606: WHICH of those two a row is comes off the row itself now
    # (`sync_state.key_kind`), through the one shared resolver — a name-keyed
    # row is no longer allowed to fall through to the id index, where an
    # orphan from a disconnected source used to land on an unrelated live
    # table whose `id` equalled that name and get served under ITS identity,
    # hash and (nonexistent) parquet stem. A legacy `'unknown'` row keeps the
    # id-first/name-second resolution until its next sync stamps it.
    #
    # The manifest itself, however, must keep exposing the actual on-disk
    # parquet stem — `table_registry.name`, what the extractor / materialize
    # pass names files after, NOT `id` — as its flat `tables{}` key and as
    # the `signed_url`/download identifier. `agnes pull` and the
    # distribution mirror job (`app/worker/kinds.py`) both treat that key as
    # a literal filename, so this key migration must never leak into it.
    all_tables = table_repo.list_all()
    registry_by_id = {t["id"]: t for t in all_tables}
    registry_by_name = {t["name"]: t for t in all_tables}

    def _reg_for(state: dict) -> dict:
        return registry_row_for_sync_state_row(state, registry_by_id, registry_by_name) or {}

    # #2606 — decided policy for a row whose provenance no longer exists: a
    # row that DECLARES a kind and that no registry row answers to is an
    # orphan, and an orphan is not manifested. It advertises a table absent
    # from the catalog, so it has no `query_mode`, no `source_type` and no
    # RBAC gate of its own; served, it either hands the caller a download for
    # something the registry never authorised or — when its key collides with
    # a live table's — smuggles itself past the accessible-id filter below
    # under that table's identity. Both kinds count: an id-keyed row whose id
    # is gone is what a failed unregister cleanup leaves behind, and it is as
    # conclusively ownerless as a name-keyed one.
    #
    # Deliberately NOT extended to a `'unknown'` row that resolves to
    # nothing: that is every legacy orphan plus every row on the DuckDB
    # app-state backend, and dropping those would be a silent flag day for
    # instances this change has no provenance for. They keep being served
    # exactly as before.
    _orphans = [s for s in all_states if is_orphan_sync_state_row(s, registry_by_id, registry_by_name)]
    if _orphans:
        # One line per manifest build, not one per row per request.
        logger.warning(
            "manifest: omitting %d sync_state row(s) whose declared provenance matches no "
            "table_registry row: %s — unregister left the bookkeeping behind, or the table "
            "was never registered (see #2606)",
            len(_orphans),
            ", ".join(sorted(str(s.get("table_id")) for s in _orphans)),
        )
        _orphan_keys = {s["table_id"] for s in _orphans}
        all_states = [s for s in all_states if s["table_id"] not in _orphan_keys]

    # The one shape #2606 cannot decide, made visible instead of silent. A row
    # with NO provenance (legacy, or any row on the DuckDB app-state backend)
    # whose key is a registry `id` belonging to a table of a DIFFERENT name is
    # either that table's own row or an orphan named after its id, and nothing
    # on the row distinguishes them. The issue weighed both ways out and chose
    # to keep serving it: withholding costs a live table its manifest entry
    # until its next sync, which a rebuild does not put back, while serving it
    # is the status quo. Keeping is the recoverable direction.
    #
    # What was missing is that the operator could not see the state at all.
    # Named here, they can end it deliberately — trigger that table's sync,
    # which rewrites the row with real provenance, or drop the row. Rows where
    # `id == name` are NOT ambiguous (both readings name the same table) and
    # are not reported.
    _ambiguous = [
        (s["table_id"], registry_by_id[s["table_id"]]["name"])
        for s in all_states
        if not s.get("key_kind") or s.get("key_kind") == KEY_KIND_UNKNOWN
        if s["table_id"] in registry_by_id and registry_by_id[s["table_id"]]["name"] != s["table_id"]
    ]
    if _ambiguous:
        logger.warning(
            "manifest: %d sync_state row(s) carry no provenance and are keyed by the id of a "
            "differently-named table, so they are served as that table on the pre-#2606 "
            "id-first rule and may not be its row at all: %s. Syncing the named table "
            "rewrites its row with real provenance and ends the ambiguity.",
            len(_ambiguous),
            ", ".join(f"{key!r} -> {name!r}" for key, name in sorted(_ambiguous)),
        )

    # Filter by user's accessible tables. `get_accessible_tables` resolves the
    # caller's accessible id set ONCE (None => admin/all) instead of the old
    # per-row `can_access_table` call — same admin shortcut and stack-gated
    # semantics, collapsed from an N+1 to a single resolution + in-memory
    # membership test (FAI-132).
    def _id_for(state):
        reg = _reg_for(state)
        return reg.get("id") or state["table_id"]

    _accessible_ids = get_accessible_tables(user, conn)
    _allowed = None if _accessible_ids is None else set(_accessible_ids)
    all_states = [s for s in all_states if _allowed is None or _id_for(s) in _allowed]

    data_dir = _get_data_dir()

    # v-next (auto-membership): resolve which of the accessible tables belong
    # to a granted-but-not-materialized data package BEFORE building the flat
    # `tables` dict, so the per-user download-skip flag can be OR'd into each
    # entry's `server_only` below. Built early (states_by_table_id only needs
    # the already-filtered `all_states`) rather than in its historical spot
    # after the flat loop, purely to make that OR possible in one pass.
    states_by_table_id = {s["table_id"]: s for s in all_states}
    from src.source_access.modes import ModeResolver
    from src.source_access.refusals import EnforcementUnresolvable

    mode_resolver = ModeResolver()
    try:
        data_packages, packaged_ids, non_download_table_names = _build_data_packages_section(
            conn,
            user,
            registry_by_name,
            states_by_table_id,
            mode_resolver,
        )
    except EnforcementUnresolvable:
        raise
    except Exception:
        logger.exception("manifest data_packages section build failed")
        raise _manifest_unavailable() from None

    # WF-2 (signed-URL distribution) — resolved ONCE per manifest build, not
    # per-table. See `_resolve_signed_url_context`'s docstring for the
    # perf/fail-open rationale. `signed_url`/`signed_url_expires_at` are
    # added ONLY to this flat `tables` dict — the shape
    # `cli/lib/pull.py:run_pull`'s download loop actually reads
    # (`manifest.get("tables", {})`, hash-compared per row). The typed
    # `data_packages[].tables[]` section (`_table_manifest_entry`) is only
    # consulted by `run_pull` to build a name-based RBAC filter, never for
    # hash/download decisions, so it intentionally does not get these
    # fields.
    _signed_url_store, _mirror_index = _resolve_signed_url_context()
    tables = {}
    for state in all_states:
        reg = _reg_for(state)
        # The flat dict's key IS the parquet stem `agnes pull` downloads
        # under and the distribution mirror uploads under — see the
        # docstring note above. Falls back to the raw sync_state key for an
        # orphaned row (no registry match at all).
        table_id = reg.get("name") or state["table_id"]
        query_mode = reg.get("query_mode") or "local"
        # #607 registry-level flag OR'd with the v-next per-user
        # auto-membership flag: authorized+listed but not downloaded until
        # the user subscribes to a local copy of the owning data package.
        registry_server_only = bool(reg.get("server_only"))
        passthrough, withheld = _bigquery_passthrough_marks(reg, mode_resolver)
        server_only = registry_server_only or table_id in non_download_table_names or (passthrough and withheld)
        entry = {
            "hash": state.get("hash", ""),
            "updated": state.get("last_sync").isoformat() if state.get("last_sync") else None,
            "size_bytes": state.get("file_size_bytes", 0),
            "rows": state.get("rows", 0),
            "query_mode": query_mode,
            # #607 — distribution flag consumed by the cli/lib/pull.py
            # download-set loop: listed here but its parquet is not fetched.
            "server_only": server_only,
            # #2536 (Devin review, PR #2618, round 5) — `server_only` above
            # deliberately OR's two different reasons a table isn't
            # downloaded: the registry row is INTRINSICALLY server_only
            # (an access policy is attached, or an admin set it directly),
            # vs. this caller merely hasn't subscribed to an auto-membership
            # package yet (`entry.materialized=False`, a per-user overlay
            # that flips back the moment they `agnes stack add`). Only the
            # FIRST case is a real "never distributable, so auto-snapshot
            # it instead" situation -- an unsubscribed table isn't supposed
            # to land on disk in ANY form, including a filtered slice, so
            # `agnes pull`'s auto-snapshot candidate check reads this
            # narrower flag, not `server_only` itself.
            "registry_server_only": registry_server_only,
            "source_type": reg.get("source_type") or "",
        }
        # Per-partition manifest — the cli/lib/pull.py download-set loop reads
        # THIS flat dict (not the typed sections), so `parts` MUST live here
        # for partitioned tables to route to the per-part sync. Added ONLY for
        # partitioned tables (like signed_url below), so single-file entries
        # stay byte-identical for old CLIs / manifest-parity tests.
        if state.get("parts") is not None:
            entry["parts"] = state.get("parts")
        if passthrough:
            entry["source_passthrough"] = True
        elif withheld:
            entry["stored_withheld"] = True
        _apply_signed_url(
            entry,
            table_id,
            query_mode=query_mode,
            server_only=server_only or withheld,
            store=_signed_url_store,
            mirror_index=_mirror_index,
        )
        tables[table_id] = entry

    # Asset hashes
    docs_dir = data_dir / "docs"
    assets = {}
    for asset_name, asset_path in [
        ("docs", docs_dir),
        ("profiles", data_dir / "src_data" / "metadata" / "profiles.json"),
    ]:
        if asset_path.exists():
            if asset_path.is_file():
                assets[asset_name] = {"hash": _file_hash(asset_path)}
            else:
                newest = max(
                    (f.stat().st_mtime for f in asset_path.rglob("*") if f.is_file()),
                    default=0,
                )
                assets[asset_name] = {"hash": str(int(newest))}

    # v49 unified-stack manifest extensions (Section 5.1).
    # DEPRECATED v49: ``tables`` dict above is kept paralel for one release —
    # older CLIs depend on it; new clients prefer ``direct_tables`` +
    # ``data_packages[].tables``. ``data_packages``/``packaged_ids`` were
    # already resolved above (needed early for the flat-dict download-skip
    # overlay); only the remaining sections build here.
    try:
        memory_domains = _build_memory_domains_section(conn, user)
    except Exception:
        logger.exception("manifest memory_domains section build failed")
        raise _manifest_unavailable() from None
    try:
        direct_tables = _build_direct_tables_section(
            conn,
            user,
            registry_by_name,
            states_by_table_id,
            packaged_ids,
        )
    except Exception:
        logger.exception("manifest direct_tables section build failed")
        raise _manifest_unavailable() from None
    try:
        knowledge_artifacts = _build_knowledge_artifacts_section(user)
    except Exception:
        logger.exception("manifest knowledge_artifacts section build failed")
        raise _manifest_unavailable() from None

    manifest = {
        "tables": tables,
        "assets": assets,
        "server_time": datetime.now(UTC).isoformat(),
        "data_packages": data_packages,
        "memory_domains": memory_domains,
        "direct_tables": direct_tables,
        "knowledge_artifacts": knowledge_artifacts,
        # #2536 (follow-up to #1979) — resolved cost cap for `agnes pull`'s
        # auto-snapshot of an access-policied `server_only` table, mirroring
        # `data_source.bigquery.max_bytes_per_materialize`'s own pattern
        # (single source of truth: `app.instance_config.get_value`). The
        # CLI runs on the analyst's laptop with no access to instance.yaml,
        # so the resolved value rides the manifest instead of a config file
        # lookup. `0` disables auto-snapshot entirely (today's plain skip,
        # no scan attempted); a pre-this-feature CLI simply ignores the key.
        "access_policy_auto_snapshot_max_bytes": _resolve_access_policy_auto_snapshot_max_bytes(),
    }
    passthrough_tables, withheld_stored = _bigquery_stored_marks(all_tables, _allowed, mode_resolver)
    if passthrough_tables:
        manifest["source_passthrough"] = {"bigquery": passthrough_tables}
    if withheld_stored:
        manifest["withheld_stored"] = withheld_stored
    return manifest


MANIFEST_RETRY_AFTER_SECONDS = 5


def _manifest_unavailable() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "error": "manifest_unavailable",
            "message": "The server could not build the full manifest right now. Nothing was changed; retry shortly.",
        },
        headers={"Retry-After": str(MANIFEST_RETRY_AFTER_SECONDS)},
    )


def _bigquery_stored_marks(
    all_tables: list[dict], allowed: set | None, mode_resolver=None
) -> tuple[list[str], list[str]]:
    from src.source_access import modes

    resolver = mode_resolver or modes.ModeResolver()
    passthrough: set[str] = set()
    withheld: set[str] = set()
    for row in all_tables:
        if (row.get("source_type") or "") != "bigquery":
            continue
        is_passthrough, is_withheld = _bigquery_passthrough_marks(row, resolver)
        if not (is_passthrough or is_withheld):
            continue
        if allowed is not None and row.get("id") not in allowed:
            continue
        keys = {str(k) for k in (row.get("id"), row.get("name")) if k}
        (passthrough if is_passthrough else withheld).update(keys)
    return sorted(passthrough), sorted(withheld)


def _resolve_access_policy_auto_snapshot_max_bytes() -> int:
    """``access_policy_auto_snapshot_max_bytes`` switch (default 10 GiB),
    resolved through the single ``app.switches.switch_value`` path (env var >
    server-config overlay > instance.yaml base > default) so this cap is
    live-editable from ``/admin/server-config`` like any other switch,
    instead of a static instance.yaml-only key. A non-numeric override
    (should be unreachable -- ``switch_value`` already coerces) falls back
    to the switch's own default rather than raising, since a malformed
    operator value must never break every subsequent ``agnes pull``.
    """
    from app.switches import switch_value

    raw = switch_value("access_policy_auto_snapshot_max_bytes")
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = 10 * 2**30
    return max(0, n)


@router.get("/manifest")
def sync_manifest(
    user=Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Return hash-based manifest of all synced data, filtered per user.

    Side-effect: stamps ``users.last_pull_at`` so the /home status frame
    can show when the analyst last pulled. This GET is the canonical
    "I am about to sync" signal — agnes pull hits it first, then
    downloads parquets whose hash changed. UI bumps (manifest browsed in
    a browser session) also count; cheap and accurate enough for a
    homepage card.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.auth.view_as import active_ticket

    # ``last_pull_at`` / the audit row belong to a HUMAN pull. A restricted
    # principal (co-session or agent-session sandbox) has no user row to
    # stamp — and an agent pulling on its own schedule must not masquerade
    # as its owner in the /home "last pulled" card.
    #
    # A read-only view-as session must not write either, and it does NOT fall
    # out of the check above: the swapped identity is deliberately a plain
    # dict (the target's live user row) so that every `get_current_user` call
    # site treats it as an ordinary user — exactly what sails past an
    # `isinstance(user, PRINCIPAL_TYPES)` test. The read-only middleware
    # cannot catch it either: it refuses by METHOD, and this is a GET. Both
    # nets miss this shape. Left unguarded, an admin merely LOOKING at someone
    # bumps that person's real `last_pull_at` and emits a `sync.pull_started`
    # event under their name; worse, an admin who opened view-as to
    # investigate a stale pull would overwrite the evidence they came to read.
    #
    # The AUDIT ROW is deliberately still written: it is not a breach but the
    # record of what the viewer looked at, and `src/audit_context.py` already
    # re-attributes it to them. Suppressing it would make view-as the one way
    # to read a sensitive surface and leave no trace — the opposite of what
    # this mode owes. Only the two writes with no such interception are
    # skipped: the stamp on the target's row, and the usage event under their
    # name.
    viewing_as = active_ticket() is not None
    if not isinstance(user, PRINCIPAL_TYPES):
        try:
            if not viewing_as:
                users_repo().update(user["id"], last_pull_at=datetime.now(UTC))
            # Also emit an audit_log row so /me/stats Sync activity has a
            # timeline of pulls (the column UPDATE only retains the most
            # recent one). Action `manifest.fetch` covers both `agnes pull`
            # via PAT and browser-driven manifest peeks; clients can
            # disambiguate via client_kind.
            audit_repo().log(
                user_id=user["id"],
                action="manifest.fetch",
                resource="manifest",
                result="success",
                client_kind="api",
            )
        except Exception:
            # Never block a pull because the stamp UPDATE / audit row hit a
            # transient issue (locked WAL, partial migration window). The
            # manifest itself is the load-bearing payload.
            pass
        # v49 Section 9.2 — emit a server-side ``sync.pull_started`` event so
        # /admin/telemetry can count distinct pulls per user per day. Best-effort.
        # Skipped under view-as for the same reason as the stamp above: the
        # event carries the TARGET's id and email, and telemetry counting
        # "distinct pulls per user" must not count somebody being looked at as
        # a pull they made.
        try:
            if not viewing_as:
                usage_repo().emit_server_event(
                    event_type="sync.pull_started",
                    user_id=user["id"],
                    username=user.get("email") or user["id"],
                    props={"client_kind": client_kind_from_user(user)},
                )
        except Exception:
            pass
    return _build_manifest_for_user(conn, user)


# ---- Pull confirm (Phase 7, Task 7.6) ----


class PullConfirmTypeReport(BaseModel):
    added: int = 0
    updated: int = 0
    removed: int = 0


class PullConfirmRequest(BaseModel):
    """Per-type aggregate the CLI submits after every pull finishes.

    Pairs with the ``sync.pull_started`` event emitted by GET /manifest
    so admin telemetry can compute pull-success rates + duration
    distributions. Optional fields fall back to zero counts — older CLI
    versions that don't track a section emit nothing for it.
    """

    duration_ms: int | None = None
    direct_tables: PullConfirmTypeReport | None = None
    data_packages: PullConfirmTypeReport | None = None
    memory_domains: PullConfirmTypeReport | None = None
    errors: int = 0


@router.post("/pull-confirm")
def pull_confirm(
    payload: PullConfirmRequest,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Telemetry hook the CLI fires at the end of every ``agnes pull``.

    Best-effort: a telemetry insert failure must NOT bubble up to the
    CLI (the user already has their parquets, the pull succeeded). The
    response is a fixed shape ``{"recorded": True}`` so older clients
    that ignore the body keep working when the field set evolves.
    """
    props: dict = {
        "duration_ms": payload.duration_ms,
        "errors": payload.errors,
        "client_kind": client_kind_from_user(user),
    }
    for section in ("direct_tables", "data_packages", "memory_domains"):
        section_payload = getattr(payload, section)
        if section_payload is not None:
            props[f"{section}_added"] = section_payload.added
            props[f"{section}_updated"] = section_payload.updated
            props[f"{section}_removed"] = section_payload.removed

    try:
        usage_repo().emit_server_event(
            event_type="sync.pull_completed",
            user_id=user["id"],
            username=user.get("email") or user["id"],
            props=props,
        )
    except Exception:
        logger.warning("usage_events emit failed for sync.pull_completed")
    log_safe(
        user_id=user["id"],
        action="sync.pull_confirmed",
        resource="sync:pull",
        params={k: v for k, v in props.items() if k != "client_kind"},
        result="success",
    )
    return {"recorded": True}


# ---- Status ----


class SyncStatusResponse(BaseModel):
    """Whether a sync is currently in flight on this app process."""

    locked: bool
    cancel_enabled: bool = False


@router.get("/status", response_model=SyncStatusResponse)
def sync_status():
    """Whether a sync is currently in flight on this app process.

    Public (no auth) — used by the host-side ``agnes-auto-upgrade.sh``
    cron to decide whether to skip a `docker compose up -d` that would
    kill a running extractor / materialized pass mid-flight. Cheap to
    serve (single Lock.locked() check) and contains no sensitive data.

    Returns:
        ``{"locked": bool}`` — True if `_sync_lock` is currently held by
        a `_run_sync` invocation, OR a `data-refresh` job was triggered
        within the last ``_TRIGGER_HOLD_SEC`` seconds (so the worker loop
        hasn't yet claimed it and acquired the lock). Without the
        trigger-hold window, an auto-upgrade probe firing in the gap
        between the trigger handler's response and the worker's
        ``_sync_lock.acquire()`` would see ``locked=False`` and proceed
        with ``up -d`` — killing the just-spawning extractor.
    """
    locked = _sync_lock.locked()
    if not locked and _recent_trigger_at:
        # Monotonic deadline; clock skew / DST jumps don't matter.
        locked = (time.monotonic() - _recent_trigger_at) < _TRIGGER_HOLD_SEC
    from app.switches import switch_value

    return {"locked": locked, "cancel_enabled": bool(switch_value("data_sync_cancel"))}


# ---- Trigger ----

#: Shared idempotency key for every `data-refresh` job enqueued from this
#: process — the scheduler (services/scheduler/__main__.py) enqueues its
#: cadence-driven `data-refresh` row under the SAME key, so an operator's
#: manual trigger and the next scheduled tick dedup into one queued/running
#: job instead of racing two extractor subprocesses.
_DATA_REFRESH_IDEMPOTENCY_KEY = "sync"


class TriggerSyncResponse(BaseModel):
    """``POST /api/sync/trigger``'s success shape (a new job was enqueued)."""

    status: Literal["triggered"]
    tables: list[str] | Literal["all"]
    source: str
    job_id: str
    message: str


@router.post("/trigger", response_model=TriggerSyncResponse)
def trigger_sync(
    body: Any | None = Body(None),
    source: str | None = Query(
        None,
        description=(
            "Restrict the rebuild to one registered source_type (e.g. `keboola`, `bigquery`). Omit for a full sweep."
        ),
    ),
    user: dict = Depends(require_admin),
):
    """Trigger data sync from configured source. Admin only.

    Enqueues a ``data-refresh`` job (``src/repositories/jobs.py``, worker
    runtime wave-2B) instead of running the sync inline via
    ``BackgroundTasks`` — the worker loop (in-process by default; a
    dedicated ``worker`` role/process on split deployments) claims and
    executes it. This is the SAME queue + idempotency key
    (``"sync"``) the scheduler's cadence-driven trigger uses
    (``services/scheduler/__main__.py``), so a manual trigger and the next
    scheduled tick collapse into one in-flight job instead of racing two
    extractor subprocesses.

    Body accepts three shapes (all optional — empty body / `null` syncs
    every registered table):

      - ``["kbc_job", "orders"]`` — bare JSON array of table ids
      - ``{"tables": ["kbc_job", "orders"]}`` — object with a ``tables``
        key (matches the wire shape of the response, more discoverable
        for clients building requests by hand)
      - ``null`` / no body — sync everything

    Both array forms have shipped at different times; accepting both
    keeps older clients (PR-build CLIs, helper scripts) working while
    surfacing the shape that mirrors the response payload. Anything
    else returns HTTP 422 with a structured detail.

    ``?source=<source_type>`` scopes the rebuild to a single registered
    source (partial rebuild): only that source's local + materialized
    rows are rebuilt, and the other source's ``extract.duckdb`` is left
    untouched. Useful on dual-source deployments where a BQ refresh
    should not pay the cost of re-extracting every Keboola table.

    Returns 409 (``detail={"error": "sync_already_in_progress", "job_id":
    ...}``) if a ``data-refresh`` job is already queued or running under
    the shared ``"sync"`` idempotency key — this status code is kept
    (rather than 200 ``already_running``) because `agnes admin sync`
    (``cli/commands/admin.py``) and the admin web UI
    (``app/web/templates/admin_sync.html``) both branch on 409 today for a
    friendlier "already running" message; both now also get ``job_id`` in
    the body. On success (a new job was enqueued), the response keeps its
    existing shape plus ``job_id`` so a caller can poll
    ``GET /api/jobs/{job_id}``.

    The 200-vs-409 decision is made from ``enqueue()``'s own ``"deduped"``
    return key (see ``JobsRepository.enqueue`` docstring), not a
    pre-``enqueue()`` peek at the job queue. A separate peek-then-enqueue
    is inherently racy: two concurrent triggers can both see "no in-flight
    job" during the peek, then both call ``enqueue()`` — the loser's call
    dedups server-side (returns the winner's row), but a pre-check-based
    handler has no way to tell it apart from "I just created this job",
    so it would incorrectly report 200 "triggered" for a job it didn't
    create. Branching on the return value of the SAME ``enqueue()`` call
    that produced ``job`` is race-free: only the caller whose row was
    actually inserted (``deduped=False``) gets 200.
    """
    if body is None:
        tables: list[str] | None = None
    elif isinstance(body, list):
        tables = list(body)
    elif isinstance(body, dict):
        tables = body.get("tables")
        if tables is not None and not isinstance(tables, list):
            raise HTTPException(
                status_code=422,
                detail="`tables` must be a list of strings",
            )
    else:
        raise HTTPException(
            status_code=422,
            detail=("body must be a list of table ids, an object with a `tables` list, or null"),
        )
    if tables is not None and not all(isinstance(t, str) for t in tables):
        raise HTTPException(
            status_code=422,
            detail="all entries in `tables` must be strings",
        )

    # Normalize + validate the `?source=` partial-rebuild filter. Reuse the
    # registry's canonical source-type set so an unknown value fails fast
    # with a clear 422 instead of silently rebuilding nothing.
    if source is not None:
        source = source.strip().lower()
        if not source:
            source = None
    if source is not None:
        from app.api.admin import _VALID_SOURCE_TYPES

        if source not in _VALID_SOURCE_TYPES:
            raise HTTPException(
                status_code=422,
                detail=(f"source must be one of {sorted(_VALID_SOURCE_TYPES)}, got {source!r}"),
            )

    _t0 = time.monotonic()
    resource = ((tables[0] if len(tables) == 1 else f"{len(tables)} tables") if tables else "all_tables")[:256]

    # NOTE: the old `if _sync_lock.locked(): raise HTTPException(409, ...)`
    # fast-fail that used to live here is gone. `_sync_lock` now only ever
    # gets acquired inside `_run_sync` itself (see its module-level
    # docstring), which the WORKER calls from its own job handler
    # (`app.worker.kinds._run_data_refresh`) — potentially in a different
    # process than this one on a role-split deployment. Checking THIS
    # process's `_sync_lock` here would say "not locked" even while a
    # worker elsewhere is mid-sync, so it can no longer serve as the
    # "already in progress" signal. `enqueue()`'s own `"deduped"` return
    # key is the authoritative source of that signal now — a pre-check
    # peek here would race a concurrent trigger between the peek and this
    # very `enqueue()` call (see the docstring above).
    job = jobs_repo().enqueue(
        "data-refresh",
        stamp_request_id({"tables": tables, "source": source}),
        idempotency_key=_DATA_REFRESH_IDEMPOTENCY_KEY,
    )
    already_in_progress = job["deduped"]

    if already_in_progress:
        try:
            audit_repo().log(
                user_id=user.get("id"),
                action="sync.trigger",
                resource=resource,
                params={
                    "requested_at": datetime.now(UTC).isoformat(),
                    "tables": tables,
                    "source": source,
                    "job_id": job["id"],
                },
                result="error.in_progress",
                client_kind=client_kind_from_user(user),
            )
        except Exception:
            logger.exception("audit_log write failed for sync.trigger (in_progress); continuing")
        raise HTTPException(
            status_code=409,
            detail={"error": "sync_already_in_progress", "job_id": job["id"]},
        )

    # Stamp the trigger time so `/api/sync/status` reports locked=True for
    # the next ``_TRIGGER_HOLD_SEC`` seconds. Best-effort now, not a precise
    # race-cover: in the default single-container topology the worker loop
    # runs in THIS process, so `_run_sync` (called from the job handler)
    # still acquires the module-level `_sync_lock` here once the worker
    # claims the job — but that claim can now lag the enqueue by up to a
    # worker poll interval, not the few-hundred-ms `BackgroundTasks` dispatch
    # gap this window was originally sized for.
    global _recent_trigger_at
    _recent_trigger_at = _t0
    try:
        audit_repo().log(
            user_id=user.get("id"),
            action="sync.trigger",
            resource=resource,
            params={
                "requested_at": datetime.now(UTC).isoformat(),
                "tables": tables,
                "source": source,
                "job_id": job["id"],
            },
            result="success",
            duration_ms=int((time.monotonic() - _t0) * 1000),
            client_kind=client_kind_from_user(user),
        )
    except Exception:
        logger.exception("audit_log write failed for sync.trigger; continuing")
    return {
        "status": "triggered",
        "tables": tables or "all",
        "source": source or "all",
        "job_id": job["id"],
        "message": "Data sync enqueued. Check GET /api/jobs/{job_id} or /api/health for progress.",
    }


_DATA_REFRESH_KIND = "data-refresh"
_LIVE_JOB_STATUSES = ("queued", "running")
_LIVE_SYNC_JOBS_BATCH = 500
_CANCEL_RERUN_NOTE = (
    "The scheduler starts a data sync on every tick (every 15 minutes by default), so the tables of this run "
    "will most likely sync again on the next one. To keep a table from syncing, set its schedule to manual on "
    "the Tables page."
)


class CancelSyncRequest(BaseModel):
    job_id: str | None = None


class CancelledSyncJob(BaseModel):
    job_id: str
    was: Literal["queued", "running"]


class CancelSyncResponse(BaseModel):
    status: Literal["cancelled"]
    cancelled: list[CancelledSyncJob]
    message: str


def _cancel_requested_sync_job(job_id: str) -> list[dict]:
    repo = jobs_repo()
    job = repo.get(job_id)
    if job is None or job.get("kind") != _DATA_REFRESH_KIND:
        raise HTTPException(status_code=404, detail={"error": "sync_job_not_found", "job_id": job_id})
    if job.get("status") not in _LIVE_JOB_STATUSES:
        raise HTTPException(
            status_code=409,
            detail={"error": "sync_not_active", "job_id": job_id, "status": job.get("status")},
        )
    if not repo.cancel(job_id, error="cancelled_by_admin"):
        return []
    return [{"job_id": job_id, "was": job["status"]}]


def _cancel_every_live_sync_job() -> list[dict]:
    repo = jobs_repo()
    cancelled: list[dict] = []
    while True:
        done_in_round = 0
        scans = [
            repo.list(status=status, kind=_DATA_REFRESH_KIND, limit=_LIVE_SYNC_JOBS_BATCH)
            for status in _LIVE_JOB_STATUSES
        ]
        scans.append(repo.list(kind=_DATA_REFRESH_KIND, limit=_LIVE_SYNC_JOBS_BATCH))
        for job in (job for scan in scans for job in scan if job.get("status") in _LIVE_JOB_STATUSES):
            if repo.cancel(str(job["id"]), error="cancelled_by_admin"):
                cancelled.append({"job_id": str(job["id"]), "was": job["status"]})
                done_in_round += 1
        if done_in_round == 0:
            return cancelled


@router.post("/cancel", response_model=CancelSyncResponse)
def cancel_sync(
    body: CancelSyncRequest | None = Body(None),
    user: dict = Depends(require_admin),
):
    from app.switches import switch_value

    if not switch_value("data_sync_cancel"):
        raise HTTPException(status_code=404, detail="Not Found")
    requested_job_id = body.job_id if body is not None else None
    if requested_job_id is not None:
        cancelled = _cancel_requested_sync_job(requested_job_id)
    else:
        cancelled = _cancel_every_live_sync_job()
    if not cancelled:
        raise HTTPException(status_code=409, detail={"error": "no_active_sync", "job_id": requested_job_id})
    log_safe(
        user_id=user.get("id"),
        action="sync.cancel",
        resource=f"job:{cancelled[0]['job_id']}" if len(cancelled) == 1 else f"{len(cancelled)} sync jobs",
        params={"job_ids": [c["job_id"] for c in cancelled], "was": [c["was"] for c in cancelled]},
        client_kind=client_kind_from_user(user),
    )
    running = any(c["was"] == "running" for c in cancelled)
    stopping = (
        "A running Keboola extraction stops at the worker's next heartbeat (within about two minutes with the "
        "default settings); a materialized query, custom connector or "
        "table profile already in progress finishes first, and the rest of the run is skipped. "
        if running
        else ""
    )
    return {
        "status": "cancelled",
        "cancelled": cancelled,
        "message": f"Data sync cancelled. {stopping}{_CANCEL_RERUN_NOTE}",
    }


# ---- Sync Settings (dataset subscriptions) ----


class SyncSettingsUpdate(BaseModel):
    datasets: dict  # {dataset_name: bool}


@router.get("/settings")
def get_sync_settings(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Get user's dataset sync settings."""
    repo = sync_settings_repo()
    settings = repo.get_user_settings(user["id"])
    enabled = repo.get_enabled_datasets(user["id"])
    return {
        "user_id": user["id"],
        "settings": settings,
        "enabled_datasets": enabled,
    }


@router.post("/settings")
def update_sync_settings(
    request: SyncSettingsUpdate,
    user=Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Update user's dataset sync settings.

    A dataset can only be enabled when the user has access (via
    ``resource_grants(group, "table", dataset)`` or Admin membership). The
    user_sync_settings layer is per-user preference, not authorization —
    the gate stops users from enabling sync on tables they cannot read.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(403, "co_session cannot mutate user settings")
    from app.auth.access import can_access
    from app.resource_types import ResourceType

    settings_repo = sync_settings_repo()
    results = {}
    for dataset, enabled in request.datasets.items():
        if not can_access(user["id"], ResourceType.TABLE.value, dataset, conn):
            results[dataset] = {"error": "no permission"}
            continue
        settings_repo.set_dataset_enabled(user["id"], dataset, enabled)
        results[dataset] = {"enabled": enabled}

    log_safe(
        user_id=user["id"],
        action="sync.settings_update",
        resource="sync:settings",
        params={"datasets": sorted(request.datasets.keys())},
    )
    return {"updated": results}


# ---- Table Subscriptions ----


class TableSubscriptionUpdate(BaseModel):
    table_mode: str = "all"  # "all" or "explicit"
    tables: dict = Field(default_factory=dict, max_length=500)  # {table_name: bool}


@router.get("/table-subscriptions")
def get_table_subscriptions(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Get user's per-table subscription settings."""
    repo = sync_settings_repo()
    settings = repo.get_user_settings(user["id"])
    return {"user_id": user["id"], "subscriptions": settings}


@router.post("/table-subscriptions")
def update_table_subscriptions(
    request: TableSubscriptionUpdate,
    user=Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Update per-table subscription preferences.

    Mirrors the RBAC gate in POST /settings: a table can only be subscribed
    to when the user holds a resource_grants row for it (or is Admin). This
    prevents an authenticated user from subscribing to tables they cannot read.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(403, "co_session cannot mutate user settings")
    from app.auth.access import can_access
    from app.resource_types import ResourceType

    repo = sync_settings_repo()
    results = {}
    for table_name, enabled in request.tables.items():
        if not can_access(user["id"], ResourceType.TABLE.value, table_name, conn):
            results[table_name] = {"error": "no permission"}
            continue
        repo.set_dataset_enabled(user["id"], table_name, enabled)
        results[table_name] = {"enabled": enabled}
    log_safe(
        user_id=user["id"],
        action="sync.subscriptions_update",
        resource="sync:table_subscriptions",
        params={"table_mode": request.table_mode, "tables": sorted(request.tables.keys())},
    )
    return {"table_mode": request.table_mode, "updated": results}
