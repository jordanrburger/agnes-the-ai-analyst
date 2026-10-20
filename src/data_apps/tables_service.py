"""Orchestration for app-owned tables (hosted data apps write-back).

Composes the pure schema/naming primitives (`src.data_apps.tables`), the
parquet-writing layer (`src.data_apps.tables_store`), and the declaration
repository (`src.repositories.data_app_tables_repo`, PG-only) into the five
operations every caller — REST (`app/api/data_apps_tables.py`), the CLI, MCP,
the deploy hook (task F's `apply_tables_file`), draft teardown (task F's
`purge_all_for_app`), and nightly compaction (task G) — shares. Deliberately
importable without FastAPI: nothing here depends on `fastapi`, `Request`, or
any HTTP status code, so a caller maps the typed exceptions below to whatever
status/response shape its own surface needs.

Every mutation follows the same shape: validate (pure, `src.data_apps.tables`)
-> touch parquet under the table's advisory lock (`src.data_apps.tables_store
.table_lock`) -> update the declaration row (`data_app_tables_repo()`) ->
best-effort refresh the master views (`SyncOrchestrator.rebuild_source`,
mirroring `src/ingest/tabular.py`'s own best-effort rebuild) -> one audit row
via `log_safe`. The parquet write and the declaration-row write are
deliberately two different systems with no shared transaction — a crash
between them leaves an orphan (a parquet part with no `data_app_tables` row
bump, or vice versa) that a future reconciliation pass would need to notice;
today, like `src/ingest/tabular.py`, this is an accepted trade-off, not a
guarantee this module makes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.exc import IntegrityError

from src.audit_helpers import log_safe
from src.data_apps import tables, tables_store
from src.data_apps.git_repos import blob_size, read_blob
from src.repositories import (
    RequiresPostgresBackend,
    data_app_tables_repo,
    data_apps_repo,
    data_packages_repo,
    sync_state_repo,
    table_registry_repo,
    view_ownership_repo,
)

logger = logging.getLogger(__name__)

__all__ = [
    "QuotaExceeded",
    "TableIdTaken",
    "TableInDataPackages",
    "TableLimits",
    "TableNotDeclared",
    "TooFragmented",
    "append_rows",
    "apply_tables_file",
    "declare_table",
    "delete_table",
    "get_table",
    "list_tables",
    "purge_all_for_app",
]


class TableNotDeclared(Exception):
    """No `data_app_tables` row exists for `(app_id, table)`."""

    def __init__(self, table: str) -> None:
        self.table = table
        super().__init__(f"table not declared: {table!r}")


class TableInDataPackages(Exception):
    def __init__(self, table: str, packages: list[dict]) -> None:
        self.table = table
        self.packages = packages
        super().__init__(f"table is a member of data packages: {table!r}")


class TableIdTaken(Exception):
    """The derived view name is already registered to a DIFFERENT app.

    `view_name_for` is injective per app slug, so this only fires on a
    genuine cross-app collision (never on re-declaring one's own table,
    which is the evolve path in `declare_table`).
    """

    def __init__(self, view: str) -> None:
        self.view = view
        super().__init__(f"table id already registered to another app: {view!r}")


class IdempotencyKeyConflict(Exception):
    pass


class QuotaExceeded(Exception):
    """A configured cap (`TableLimits`) was exceeded.

    `code` is the stable, machine-matchable string a caller renders back
    (e.g. `"tables_quota_exceeded"`) — the SAME code names both the
    tables-per-app cap (`declare_table`) and the bytes-per-app cap
    (`append_rows`); callers pick their own HTTP status per route since the
    two mean different things at different surfaces (409 vs 413).
    """

    def __init__(self, code: str, detail: dict | None = None) -> None:
        self.code = code
        self.detail = detail or {}
        super().__init__(f"{code}: {self.detail}")


class TooFragmented(Exception):
    """A table has too many parquet parts even after inline compaction."""

    def __init__(self, table: str) -> None:
        self.table = table
        super().__init__(f"too many parquet parts for table: {table!r}")


@dataclass(frozen=True)
class TableLimits:
    """Config-driven caps for the app-owned tables surface.

    Built from `app.api.data_apps._effective_config()`'s flat
    `tables_*` keys (see `CLAUDE.md` -> "Config"); every field has a
    default matching `_CONFIG_DEFAULTS` so a bare `TableLimits()` is a
    valid, standalone value for tests and for callers (task G's
    compaction sweep) that only need the two `compact_*` fields.
    """

    max_tables_per_app: int = 20
    max_columns: int = 200
    max_rows_per_request: int = 1000
    max_request_bytes: int = 5242880
    max_bytes_per_app: int = 2147483648
    inline_compact_threshold: int = 256
    max_parts_per_table: int = 4096
    compact_after_hours: int = 6
    compact_max_bytes: int = 4294967296

    @classmethod
    def from_config(cls, cfg: dict) -> TableLimits:
        """Build from the flat ``data_apps.tables_*`` config keys.

        Every cap is coerced to a POSITIVE int; a missing, non-numeric,
        zero or negative value falls back to the field's default with one
        warning naming the key — a typo in instance.yaml must degrade to the
        shipped default, never to "every write is refused" or to a
        ``TypeError`` inside an append.
        """
        defaults = cls()
        keys = {
            "max_tables_per_app": "tables_max_tables_per_app",
            "max_columns": "tables_max_columns_per_table",
            "max_rows_per_request": "tables_max_rows_per_request",
            "max_request_bytes": "tables_max_request_bytes",
            "max_bytes_per_app": "tables_max_bytes_per_app",
            "inline_compact_threshold": "tables_inline_compact_threshold",
            "max_parts_per_table": "tables_max_parts_per_table",
            "compact_after_hours": "tables_compact_after_hours",
            "compact_max_bytes": "tables_compact_max_bytes",
        }
        values: dict[str, int] = {}
        for field, key in keys.items():
            values[field] = _positive_int(cfg.get(key), getattr(defaults, field), key)
        if values["max_parts_per_table"] < values["inline_compact_threshold"]:
            logger.warning(
                "data_apps.tables_max_parts_per_table (%d) is below tables_inline_compact_threshold (%d); "
                "raising it to match so appends can still trigger inline compaction before hitting the cap",
                values["max_parts_per_table"],
                values["inline_compact_threshold"],
            )
            values["max_parts_per_table"] = values["inline_compact_threshold"]
        return cls(**values)


def _positive_int(raw: object, default: int, key: str) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        logger.warning("data_apps.%s=%r is not an integer; using the default %d", key, raw, default)
        return default
    if isinstance(raw, bool) or value < 1:
        logger.warning("data_apps.%s=%r must be a positive integer; using the default %d", key, raw, default)
        return default
    return value


def _extracts_dir() -> Path:
    # Lazy import — mirrors `src/ingest/tabular.py::_extracts_dir` so both
    # ingestion paths land under the same DATA_DIR-derived root the
    # orchestrator's rebuild scan already walks, without a second source of
    # truth for where DATA_DIR resolves.
    from src.db import _get_data_dir

    return _get_data_dir() / "extracts"


def _source_dir(source_name: str) -> Path:
    return tables_store.source_dir_for(_extracts_dir(), source_name)


# --- durable "a rebuild is still owed" markers -----------------------------
# `_best_effort_rebuild` never fails the request that triggered it, but on the
# DuckLake analytics backend a skipped rebuild has a visible consequence: rows
# just appended stay invisible, a deleted table stays queryable, a new table
# has no master view. Process-local state (the debounce dicts, a daemon
# `threading.Timer`) does not survive a worker restart, so every rebuild the
# platform still OWES is also recorded as a marker file under
# `${DATA_DIR}/extracts/.data_app_rebuild_pending/<source>`; the next
# append-side scheduling pass, the next declaration on that source, and the
# nightly compaction sweep all pick pending markers up and clear them once a
# rebuild succeeds. A marker is data, never a lock.
_PENDING_DIR_NAME = ".data_app_rebuild_pending"


def _pending_dir() -> Path:
    return _extracts_dir() / _PENDING_DIR_NAME


_APPEND_MARKER = "append"


def _mark_rebuild_pending(source_name: str, origin: str = "") -> None:
    try:
        d = _pending_dir()
        d.mkdir(parents=True, exist_ok=True)
        marker = d / source_name
        if origin and marker.exists():
            return
        marker.write_text(origin)
    except OSError as exc:  # pragma: no cover - a marker is best-effort bookkeeping
        logger.warning("could not record pending rebuild for %s: %s", source_name, exc)


def _clear_rebuild_pending(source_name: str | None = None) -> None:
    """Clear one source's marker, or every marker when ``source_name`` is None
    (a FULL rebuild reconciled everything)."""
    d = _pending_dir()
    if not d.is_dir():
        return
    targets = [d / source_name] if source_name else list(d.iterdir())
    for path in targets:
        path.unlink(missing_ok=True)


def _clear_append_pending(source_name: str) -> None:
    marker = _pending_dir() / source_name
    if marker.is_file() and marker.read_text() == _APPEND_MARKER:
        marker.unlink(missing_ok=True)


def pending_rebuild_sources() -> list[str]:
    d = _pending_dir()
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_file())


def rebuild_pending(source_name: str) -> bool:
    return (_pending_dir() / source_name).is_file()


def _rebuild_and_track(source_name: str, *, full_on_ducklake: bool = False) -> bool:
    """`_best_effort_rebuild` plus the durable bookkeeping: a success clears the
    source's marker (every marker after a full rebuild), a failure records one."""
    ok = _best_effort_rebuild(source_name, full_on_ducklake=full_on_ducklake)
    if ok:
        from src.analytics_backend import analytics_backend

        _clear_rebuild_pending(None if (full_on_ducklake and analytics_backend() == "ducklake") else source_name)
    else:
        _mark_rebuild_pending(source_name)
    return ok


def rebuild_if_owed(touched_sources: Iterable[str] = ()) -> bool:
    """Run ONE full rebuild if any source owes one (the nightly sweep's hook).

    ``touched_sources`` are recorded as owed FIRST (a compaction just changed
    their part set), so a crash or failure inside the rebuild leaves them
    marked for the next pass. Returns True when a rebuild ran and succeeded
    (every marker cleared), False when nothing was owed or the rebuild
    failed (markers kept).
    """
    for source_name in touched_sources:
        _mark_rebuild_pending(source_name)
    pending = pending_rebuild_sources()
    if not pending:
        return False
    # Full on every backend: a pending marker may come from a DELETE (which on
    # DuckLake only a full rebuild reconciles) and the legacy `rebuild_source`
    # is a full rebuild anyway.
    try:
        from src.orchestrator import SyncOrchestrator

        SyncOrchestrator().rebuild()
    except Exception as exc:  # noqa: BLE001
        logger.warning("recovering %d pending data-app rebuild(s) failed: %s", len(pending), exc)
        return False
    _clear_rebuild_pending(None)
    return True


def _best_effort_rebuild(source_name: str, *, full_on_ducklake: bool = False) -> bool:
    """Refresh the master views for `source_name`. Never raises; returns
    whether the rebuild succeeded.

    The durable contract (parquet + extract.duckdb + registry/declaration
    rows) is already written by the time this runs; a rebuild hiccup must
    not fail the request that triggered it — mirrors
    `src/ingest/tabular.py:170-179`.

    ``full_on_ducklake``: on the DuckLake analytics backend the per-source
    rebuild (`_do_rebuild_ducklake(only_source=...)`) re-ingests CURRENT
    tables but never drops a `lake.main` view whose table no longer exists —
    only the full rebuild reconciles stale views. A caller that just REMOVED
    a table (`delete_table`) must therefore ask for the full rebuild there,
    or the deleted rows stay queryable (to admins in particular, whose
    query path has no per-view denylist) until unrelated work rebuilds
    everything. On the legacy backend `rebuild_source` is already a full
    rebuild, so the flag changes nothing.
    """
    try:
        from src.analytics_backend import analytics_backend
        from src.orchestrator import SyncOrchestrator

        if full_on_ducklake and analytics_backend() == "ducklake":
            SyncOrchestrator().rebuild()
        else:
            SyncOrchestrator().rebuild_source(source_name)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("rebuild after data-app table change on %s failed: %s", source_name, exc)
        return False


# Debounce state for the append-time rebuild trigger, DuckLake analytics
# backend only (see `append_rows`'s module note). A plain module-level dict
# guarded by a lock is enough: the value being protected is "did we already
# trigger a rebuild for this source in the last _DEBOUNCE_INTERVAL_S", not
# anything that needs to survive a process restart.
_DEBOUNCE_INTERVAL_S = 60.0
_debounce_lock = threading.Lock()
_last_rebuild_at: dict[str, float] = {}
#: Per-source trailing-edge timer: an append that arrives INSIDE the debounce
#: window must still produce a rebuild once the window closes, or its rows
#: stay invisible on DuckLake until unrelated work happens to rebuild the
#: source. One timer per source coalesces every suppressed append in the window.
_pending_rebuild: dict[str, threading.Timer] = {}
_appended_tables: dict[str, set[str]] = {}
#: Consecutive failed append-triggered rebuilds per source (see
#: `_rebuild_for_append`); cleared by the first success or a later append.
_rebuild_failures: dict[str, int] = {}
_MAX_REBUILD_RETRIES = 10

#: Lock name (a `<source_dir>/.locks/<name>.lock` sibling of the per-table
#: locks) that serializes DECLARATIONS for one app — the quota count, the
#: bootstrap and the two persistence writes have to be one critical section
#: or two concurrent declarations can both pass `count_for_app`, and two
#: concurrent evolutions can both diff against the same stale schema and
#: overwrite each other's `update_columns`. Appends only ever take the
#: per-table lock (lock order: app → table), so writes are never blocked by
#: an unrelated table's declaration.
_APP_LOCK_NAME = "_app"

#: Deploy-time declarations file inside the app repo and its size cap
#: (`apply_tables_file`). The cap is checked with `blob_size` BEFORE fetching
#: so an oversized file is reported as such, not mistaken for a missing one.
_TABLES_FILE = "agnes-config/tables.json"
_TABLES_FILE_MAX_BYTES = 262144


@contextmanager
def table_membership_guard(table_id: str) -> Iterator[None]:
    try:
        decl = data_app_tables_repo().get_by_view_name(table_id)
    except RequiresPostgresBackend:
        decl = None
    if decl is None:
        yield
        return
    with tables_store.table_lock(_source_dir(decl["source_name"]), decl["view_name"]):
        yield


def _invalidate_schema_caches(view: str) -> None:
    from app.api.v2_catalog import invalidate_for_table

    try:
        invalidate_for_table(view)
    except Exception as exc:  # noqa: BLE001
        logger.warning("schema cache invalidation for %s failed: %s", view, exc)


def _maybe_schedule_rebuild_for_append(source_name: str, table_name: str | None = None) -> None:
    if table_name is not None:
        with _debounce_lock:
            _appended_tables.setdefault(source_name, set()).add(table_name)
    now = time.monotonic()
    with _debounce_lock:
        last = _last_rebuild_at.get(source_name, 0.0)
        remaining = _DEBOUNCE_INTERVAL_S - (now - last)
        if remaining <= 0:
            # Leading edge: nothing ran recently, rebuild right away.
            _last_rebuild_at[source_name] = now
            run_now = True
        else:
            # Trailing edge: inside the window. Arm ONE deferred rebuild for
            # the moment the window closes (a second suppressed append finds
            # the timer already armed and adds nothing), so the rows written
            # now are guaranteed to become queryable without waiting for
            # unrelated work to rebuild the source.
            run_now = False
            _arm_deferred_rebuild_locked(source_name, remaining)
        # Restart recovery: a marker left behind by a previous process (a
        # trailing-edge timer that never fired, a rebuild that kept failing)
        # is still owed — arm its trailing edge now instead of leaving those
        # rows invisible until the nightly sweep.
        for other in pending_rebuild_sources():
            if other != source_name:
                _arm_deferred_rebuild_locked(other, _DEBOUNCE_INTERVAL_S)
    if run_now:
        _rebuild_for_append(source_name)


def _arm_deferred_rebuild_locked(source_name: str, delay_s: float) -> None:
    """Arm the per-source trailing-edge timer if none is pending. Caller holds `_debounce_lock`."""
    if source_name not in _pending_rebuild:
        timer = threading.Timer(max(delay_s, 0.0), _run_deferred_rebuild, args=(source_name,))
        timer.daemon = True
        _pending_rebuild[source_name] = timer
        timer.start()


def _refresh_after_append(source_name: str) -> bool:
    from src.analytics_backend import analytics_backend

    with _debounce_lock:
        appended = _appended_tables.pop(source_name, None)
    if analytics_backend() == "ducklake":
        return _rebuild_and_track(source_name)
    try:
        from src.orchestrator import SyncOrchestrator

        SyncOrchestrator().refresh_source_sync_state(source_name, appended)
    except Exception as exc:  # noqa: BLE001
        logger.warning("provenance refresh after data-app append on %s failed: %s", source_name, exc)
        with _debounce_lock:
            if appended is not None:
                _appended_tables.setdefault(source_name, set()).update(appended)
        _mark_rebuild_pending(source_name, _APPEND_MARKER)
        return False
    _clear_append_pending(source_name)
    return True


def _rebuild_for_append(source_name: str) -> None:
    """Run the append-triggered rebuild and, if it FAILS, keep the work pending.

    `_best_effort_rebuild` swallows the failure (the append itself must not
    fail), but the rows just written are then still invisible on DuckLake —
    so a failed attempt re-arms the trailing-edge timer instead of counting
    as done, and the next window gets another try. Bounded by
    `_MAX_REBUILD_RETRIES` consecutive failures per source so a permanently
    broken rebuild is logged loudly once rather than retried forever; a
    later append starts a fresh attempt budget.
    """
    ok = _refresh_after_append(source_name)
    with _debounce_lock:
        if ok:
            _rebuild_failures.pop(source_name, None)
            return
        failures = _rebuild_failures.get(source_name, 0) + 1
        _rebuild_failures[source_name] = failures
        if failures >= _MAX_REBUILD_RETRIES:
            # The durable marker `_rebuild_and_track` just wrote stays: the
            # nightly sweep (`rebuild_if_owed`) and the next declaration on
            # this source still pick the owed rebuild up.
            logger.error(
                "DuckLake refresh for %s failed %d times in a row; giving up until the next append",
                source_name,
                failures,
            )
            _rebuild_failures.pop(source_name, None)
            return
        _arm_deferred_rebuild_locked(source_name, _DEBOUNCE_INTERVAL_S)


def _run_deferred_rebuild(source_name: str) -> None:
    """Trailing-edge half of `_maybe_schedule_rebuild_for_append`."""
    with _debounce_lock:
        _pending_rebuild.pop(source_name, None)
        _last_rebuild_at[source_name] = time.monotonic()
    _rebuild_for_append(source_name)


def declare_table(
    app_row: dict,
    table: str,
    declaration: dict,
    *,
    actor_id: str,
    declared_via: str = "api",
    limits: TableLimits,
) -> dict:
    """Create or additively evolve one app-owned table.

    Returns ``{"created": bool, "columns_added": [name, ...], "view": str,
    "table_registry_id": str, "rebuild": "ok" | "pending"}``. Raises `tables.SchemaError` /
    `tables.SchemaConflict` (validation/evolution), `TableIdTaken` (view name
    collision with a DIFFERENT app), or `QuotaExceeded`
    (`"tables_quota_exceeded"`, the per-app table-count cap).
    """
    table = tables.validate_table_name(table)
    canonical, primary_key = tables.validate_schema(
        declaration.get("columns") or [], declaration.get("primary_key"), max_columns=limits.max_columns
    )
    # `None` (key absent) means "leave the stored description alone" on an
    # evolve — only an explicit `""` clears it. `update_columns` already
    # implements that COALESCE-style semantics; `declaration.get(...)`
    # (not `.get(..., "")`) is what preserves the distinction all the way in.
    description = declaration.get("description")

    view = tables.view_name_for(app_row["slug"], table)
    source = tables.source_name_for(app_row["id"])
    source_dir = _source_dir(source)
    repo = data_app_tables_repo()

    # `primary_key` mirrors `description`: an absent key keeps the stored
    # value, an explicit `[]` clears it (`validate_schema` canonicalizes a
    # present list; `None` here means the caller said nothing about it).
    pk_given = declaration.get("primary_key") is not None

    def _register(desc: str, pk: list[str] | None) -> None:
        table_registry_repo().register(
            id=view,
            name=view,
            source_type="data_app",
            bucket=app_row["id"],
            source_table=table,
            query_mode="local",
            server_only=True,
            description=desc,
            registered_by=actor_id,
            primary_key=pk or None,
        )

    # The whole declaration is one critical section per APP (see
    # `_APP_LOCK_NAME`): the existing-row read, the diff, the schema-part
    # write, the quota count, the bootstrap and both persistence writes happen
    # under it, so concurrent declarations are serialized instead of racing
    # `count_for_app` or overwriting each other's `update_columns`.
    with tables_store.table_lock(source_dir, _APP_LOCK_NAME):
        existing = repo.get_by_app_table(app_row["id"], table)
        if existing is None:
            registry_row = table_registry_repo().get(view)
            if registry_row is not None and registry_row.get("bucket") != app_row["id"]:
                raise TableIdTaken(view)
            if repo.count_for_app(app_row["id"]) >= limits.max_tables_per_app:
                raise QuotaExceeded("tables_quota_exceeded", {"limit": limits.max_tables_per_app})

            desc = description or ""
            with tables_store.table_lock(source_dir, view):
                tables_store.bootstrap_table(source_dir, view, canonical, description=desc)
            # Registry row FIRST, declaration row second: if the second write
            # fails the retry finds no declaration, sees the registry row is
            # ours, and re-runs this branch (bootstrap and `register` are both
            # idempotent). The reverse order used to strand a table — a
            # declaration with no registry row, which a retry then mistook for
            # "already fully declared". The existing-row branch below repairs
            # that shape too, for rows created before this ordering.
            _register(desc, primary_key)
            try:
                repo.create(
                    app_id=app_row["id"],
                    app_slug=app_row["slug"],
                    table_name=table,
                    view_name=view,
                    source_name=source,
                    columns=canonical,
                    primary_key=primary_key,
                    declared_via=declared_via,
                    created_by=actor_id,
                    description=desc,
                )
            except IntegrityError:
                # Lost a cross-host race on UNIQUE(app_id, table_name) (the
                # advisory lock is host-local): the other writer's row is the
                # truth — fall through to the idempotent existing-row path.
                existing = repo.get_by_app_table(app_row["id"], table)
                if existing is None:
                    raise
            else:
                rebuild_ok = _rebuild_and_track(source)
                added_names = [c["name"] for c in canonical]
                created = True
                metadata_changed = False

        if existing is not None:
            added = tables.diff_schema(existing["columns"], canonical)  # raises SchemaConflict
            added_names = [c["name"] for c in added]
            meta_changed = (description is not None and description != (existing.get("description") or "")) or (
                pk_given and list(primary_key or []) != list(existing.get("primary_key") or [])
            )
            if added:
                with tables_store.table_lock(source_dir, view):
                    tables_store.write_schema_part(source_dir, view, canonical)
            metadata_changed = bool(meta_changed)
            if added or meta_changed:
                # `validate_schema` canonicalizes an explicit `[]` to `None`;
                # the repo reads `None` as "keep", so hand it the empty list
                # back when the caller explicitly asked to clear the key.
                repo.update_columns(
                    existing["id"],
                    canonical,
                    primary_key=(primary_key or []) if pk_given else None,
                    description=description,
                )
            # Repair: a declaration whose registry row is missing (a failed
            # earlier `register`, or an admin unregister) is not "already
            # declared" — without the registry row the table is absent from the
            # catalog and unqueryable, so put it back and rebuild.
            registry_missing = table_registry_repo().get(view) is None
            if registry_missing or meta_changed:
                _register(
                    description if description is not None else (existing.get("description") or ""),
                    primary_key if pk_given else existing.get("primary_key"),
                )
            # A rebuild is also owed when an EARLIER one on this source failed
            # (`rebuild_pending`): the master view this declaration is being
            # retried for still does not exist, so an unchanged re-declare is
            # the natural retry, not a no-op.
            rebuild_ok = True
            if added or registry_missing or rebuild_pending(source):
                rebuild_ok = _rebuild_and_track(source)
            created = False

    _invalidate_schema_caches(view)
    log_safe(
        user_id=actor_id,
        action="data_app.table_declare",
        resource=f"data_app:{app_row['slug']}",
        params={
            "table": table,
            "view": view,
            "columns": added_names,
            "created": created,
            "declared_via": declared_via,
        },
    )
    return {
        "created": created,
        "columns_added": added_names,
        "metadata_changed": metadata_changed,
        "view": view,
        "table_registry_id": view,
        # "pending": the durable contract is written but the master view is
        # not refreshed yet (rebuild failed; retried by the next declaration
        # or append on this source and by the nightly compaction sweep).
        "rebuild": "ok" if rebuild_ok else "pending",
    }


def list_tables(app_id: str) -> list[dict]:
    """Every declared table for `app_id`, stats included (row_count/size_bytes/part_count)."""
    return data_app_tables_repo().list_for_app(app_id)


def get_table(app_id: str, table: str) -> dict | None:
    """One declared table's row, or `None` if `table` was never declared."""
    return data_app_tables_repo().get_by_app_table(app_id, table)


def resync_stats(decl_id: str, source_dir: Path, view: str, *, compacted: bool) -> tuple[int, int, int]:
    """Recount the live part set and OVERWRITE the durable counters
    (`row_count`/`size_bytes`/`part_count`) — the authoritative catch-up
    after anything that changed the part set other than an append: a
    compaction, or a recovered one (`tables_store.reconcile_compaction`).
    Caller holds the table lock. Returns ``(row_count, size_bytes, part_count)``.
    """
    row_count, size_bytes, part_count = tables_store.recount(source_dir, view)
    data_app_tables_repo().set_stats(
        decl_id,
        row_count=row_count,
        size_bytes=size_bytes,
        part_count=part_count,
        last_compacted_at=datetime.now(UTC) if compacted else None,
    )
    return row_count, size_bytes, part_count


def _payload_digest(rows: list) -> str:
    canonical = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]


def append_rows(
    app_row: dict,
    table: str,
    rows: list,
    *,
    submitted_by: str | None,
    actor_id: str,
    via: str,
    limits: TableLimits,
    idempotency_key: str | None = None,
) -> dict:
    """Append a batch of rows to a declared table.

    Returns ``{"table": view, "rows_written": n, "part": filename,
    "replayed": bool}``. Raises `TableNotDeclared`, `tables.SchemaError`
    (row validation — `no_rows`/`too_many_rows`/`request_too_large`/
    `unknown_column`/`reserved_column`/`non_scalar_value`/`invalid_row`, or
    `invalid_idempotency_key`), `QuotaExceeded`
    (`"tables_quota_exceeded"`, the per-app bytes cap), `TooFragmented`
    (still over `max_parts_per_table` after an inline compaction attempt),
    or `tables_store.RowCastError` (a value that validated as scalar JSON but
    does not cast to its declared column type).

    ``idempotency_key`` (optional, client-chosen, per table) makes the append
    safe to retry: the part is published under a filename tag derived from
    the key, and a later call with the same key finds that part under the
    lock and REPLAYS it (``"replayed": True``, nothing written) instead of
    writing the submissions a second time under fresh `_submission_id`s.
    The parquet part itself is the record, so the guarantee survives a
    crash between publishing the part and updating the Postgres counters
    (which would otherwise be exactly the retry that duplicates). The replay
    window lasts until compaction merges the part away (at least
    ``tables_compact_after_hours``; sooner only if the table crosses the
    inline-compaction threshold) — a retry hours later is a new write.
    """
    repo = data_app_tables_repo()
    decl = repo.get_by_app_table(app_row["id"], table)
    if decl is None:
        raise TableNotDeclared(table)
    key = tables.validate_idempotency_key(idempotency_key)
    key_tag = tables.idempotency_part_tag(key) if key else None
    part_tag = f"{key_tag}p{_payload_digest(rows)}" if key_tag else None

    # Cheap, lock-free validation first so an obviously bad request never
    # touches the locks; it is re-run below against the declaration as it is
    # UNDER the lock, since a concurrent evolve may have widened the schema.
    tables.validate_rows(
        rows, decl["columns"], max_rows=limits.max_rows_per_request, max_bytes=limits.max_request_bytes
    )

    view = decl["view_name"]
    source = decl["source_name"]
    source_dir = _source_dir(source)

    # Rough pre-write estimate (compact UTF-8 JSON size of the validated
    # payload, the same measure the request cap uses) — not the eventual
    # parquet size, but the quota this guards is a soft, best-effort cap on
    # runaway growth, not a byte-exact accounting boundary. The real write's
    # actual size is what `record_append` folds into the durable counter
    # afterward.
    estimate = tables.payload_size_bytes(rows)

    # Lock order: app → table. The per-APP lock is what makes
    # `sum_bytes_for_app` + write a single reservation — appends to two
    # different tables of one app otherwise both pass the cap against the same
    # total. It serializes an app's appends (each is a small parquet write);
    # other apps are unaffected.
    with tables_store.table_lock(source_dir, _APP_LOCK_NAME), tables_store.table_lock(source_dir, view):
        # Re-read under the lock: the declaration may have been deleted (a
        # concurrent `delete_table` runs its whole teardown under this same
        # lock) or evolved since the lock-free read above.
        current = repo.get(decl["id"])
        if current is None:
            raise TableNotDeclared(table)
        tuples = tables.validate_rows(
            rows, current["columns"], max_rows=limits.max_rows_per_request, max_bytes=limits.max_request_bytes
        )

        if part_tag is not None:
            earlier = tables_store.find_keyed_part(source_dir, view, key_tag)
            if earlier is not None:
                earlier_digest = earlier.stem.rsplit("-", 1)[-1][len(key_tag) + 1 :]
                if earlier_digest and earlier_digest != part_tag[len(key_tag) + 1 :]:
                    raise IdempotencyKeyConflict()
                n = tables_store.part_row_count(earlier)
                _audit_append(
                    app_row, table, n=n, size=0, via=via, submitted_by=submitted_by, actor_id=actor_id, replayed=True
                )
                return {"table": view, "rows_written": n, "part": earlier.name, "replayed": True}

        part_count = current["part_count"]
        if tables_store.reconcile_compaction(source_dir, view):
            # An interrupted compaction was just finished: the durable counters
            # still describe the pre-merge part set (`part_count` most of all),
            # so recount BEFORE they gate the quota and fragmentation checks —
            # `record_append` below only ever increments.
            _, _, part_count = resync_stats(decl["id"], source_dir, view, compacted=True)

        if repo.sum_bytes_for_app(app_row["id"]) + estimate > limits.max_bytes_per_app:
            raise QuotaExceeded("tables_quota_exceeded", {"limit": limits.max_bytes_per_app})

        if part_count >= limits.inline_compact_threshold:
            tables_store.compact_parts(source_dir, view, age_hours=0, only_oldest_fraction=0.5)
            _, _, part_count = resync_stats(decl["id"], source_dir, view, compacted=True)
        if part_count >= limits.max_parts_per_table:
            raise TooFragmented(table)

        filename, n, size = tables_store.append_part(
            source_dir, view, current["columns"], tuples, submitted_by=submitted_by, part_tag=part_tag
        )
        try:
            recorded = repo.record_append(decl["id"], n, size)
        except Exception:
            # The part is already live but the request is about to FAIL: take
            # the part back (we hold the lock, nothing has counted it) so the
            # caller's retry does not write every submission a second time.
            (source_dir / "data" / view / filename).unlink(missing_ok=True)
            raise
        if not recorded:
            # The row vanished between the locked re-read and this write —
            # only possible across hosts (the advisory lock is host-local).
            # Never report rows as recorded when nothing will ever serve them.
            (source_dir / "data" / view / filename).unlink(missing_ok=True)
            raise TableNotDeclared(table)
        # Best-effort by design — see `tables_store.refresh_meta`'s own
        # docstring; nightly compaction's own refresh is the authoritative
        # catch-up on a transient failure here. Mirror the repository's
        # counter AFTER the atomic increment rather than `decl["row_count"] + n`:
        # the row read at the top of this call can be stale (inline compaction
        # above calls `set_stats`, and concurrent appends on other requests
        # advance the counter too), and `_meta.rows` is meant to mirror the
        # durable counter, not a per-request arithmetic on a snapshot.
        current = repo.get(decl["id"]) or {}
        tables_store.refresh_meta(
            source_dir,
            view,
            rows=int(current.get("row_count") or (decl["row_count"] + n)),
            size_bytes=tables_store.dir_size_bytes(source_dir, view),
        )

    _maybe_schedule_rebuild_for_append(source, view)

    _audit_append(app_row, table, n=n, size=size, via=via, submitted_by=submitted_by, actor_id=actor_id, replayed=False)
    return {"table": view, "rows_written": n, "part": filename, "replayed": False}


def _audit_append(
    app_row: dict, table: str, *, n: int, size: int, via: str, submitted_by: str | None, actor_id: str, replayed: bool
) -> None:
    log_safe(
        user_id=actor_id,
        action="data_app.table_rows_append",
        resource=f"data_app:{app_row['slug']}",
        params={
            "table": table,
            "rows": n,
            "bytes": size,
            "via": via,
            # A keyed retry that found its earlier part: nothing was written.
            "replayed": replayed,
            # Classifies WHERE `submitted_by` came from, never the value
            # itself — an email/user-id is arguably fine on its own, but a
            # bool keeps this row shaped like every other append audit entry
            # regardless of whether viewer-assertion append is even enabled.
            "submitted_by_source": (
                "viewer_token" if via == "viewer_token" else "viewer_assertion" if submitted_by else "none"
            ),
        },
    )


def delete_table(app_id: str, table: str, *, actor_id: str) -> dict:
    """Delete one declared table — parquet, registry row, declaration, and
    dependants (sync_state, view ownership).

    Raises `TableNotDeclared` if `table` was never declared for `app_id`.
    Returns the `table_registry_repo().unregister()` counts
    (`package_memberships_removed`/`grants_revoked`) plus
    ``"rebuild": "ok" | "pending"`` (see the end of the function).
    """
    repo = data_app_tables_repo()
    decl = repo.get_by_app_table(app_id, table)
    if decl is None:
        raise TableNotDeclared(table)

    view = decl["view_name"]
    source = decl["source_name"]
    source_dir = _source_dir(source)

    # The whole teardown — storage AND every catalog/declaration row — runs
    # under the app lock THEN the table lock (the same order `declare_table`
    # and `append_rows` use), so it serializes with an in-flight evolution as
    # well as with appends: an evolve that already passed its own checks
    # cannot re-register the table in the gap between our storage drop and
    # our row deletes, and an append that read the declaration before this
    # delete started finds it gone when IT re-reads under the same lock,
    # instead of recreating the directory and reporting success for rows
    # nothing will ever serve.
    with tables_store.table_lock(source_dir, _APP_LOCK_NAME), tables_store.table_lock(source_dir, view):
        # Re-read inside the critical section — a concurrent delete may have
        # already won.
        if repo.get(decl["id"]) is None:
            raise TableNotDeclared(table)
        packages = data_packages_repo()
        member_of = [p for p in packages.list_packages_of_table(view) if packages.get(p["id"])]
        if member_of:
            raise TableInDataPackages(table, member_of)
        empty = tables_store.drop_table(source_dir, view)
        counts = table_registry_repo().unregister(view)
        sync_state_repo().clear_for_table(view)
        view_ownership_repo().release(view, source)
        repo.delete(decl["id"])
        if empty:
            # Removes `.locks/<view>.lock` too, including the very file this
            # `with` block holds an (now-unlinked, still-valid-until-close) fd
            # on — safe on POSIX: the flock/close below operate on the fd,
            # not the vanished directory entry.
            # Remove the STORAGE only (data/ incl. the compaction staging dir, and
            # extract.duckdb) and keep `.locks/` in place: a waiter blocked on the
            # per-app lock holds the OLD inode, and deleting the lock file would let
            # the next caller create a fresh one and run concurrently with that
            # waiter — splitting the lock that serializes declarations. An empty
            # source dir with only `.locks/` is skipped by the orchestrator (no
            # extract.duckdb) and re-bootstrapped by the next declaration.
            shutil.rmtree(source_dir / "data", ignore_errors=True)
            (source_dir / "extract.duckdb").unlink(missing_ok=True)
            (source_dir / "extract.duckdb.wal").unlink(missing_ok=True)

    # A REMOVED table needs the stale master view dropped, which on DuckLake
    # only the full rebuild does — see `_best_effort_rebuild`. A failure here
    # is recorded as owed (`_rebuild_and_track`): the storage and rows are
    # gone, but the master view is still queryable until the next declaration,
    # append or nightly sweep on this instance rebuilds — so the caller and
    # the audit row both see "pending", never a silent success.
    rebuild_ok = _rebuild_and_track(source, full_on_ducklake=True)
    rebuild = "ok" if rebuild_ok else "pending"

    log_safe(
        user_id=actor_id,
        action="data_app.table_delete",
        resource=f"data_app:{decl['app_slug']}",
        params={"table": table, "view": view, "rebuild": rebuild, **counts},
    )
    return {**counts, "rebuild": rebuild}


def apply_tables_file(
    app_row: dict,
    repo_slug: str,
    ref: str,
    actor_id: str,
    *,
    limits: TableLimits,
    may_change_data_packages: bool = True,
) -> dict:
    """Apply an `agnes-config/tables.json` blob at deploy time (deploy hook).

    Soft-fail throughout — a malformed file or a bad individual table entry
    never raises past this function; the caller (``deploy_data_app``) folds
    the return value into the deploy response and the deploy proceeds either
    way. Return shapes:

    - No file at `repo_slug@ref`: ``{"status": "skipped", "reason": "no_file"}``.
    - The file doesn't parse (bad JSON / wrong outer shape / too large):
      ``{"status": "error", "error": <code>, "detail": {...}}``.
    - The Postgres app-state backend isn't available (DuckDB-backed
      instance — `data_app_tables` is PG-only, see `CLAUDE.md` -> "Dual-backend
      discipline"): ``{"status": "error", "error": "requires_postgres_backend",
      "detail": {"feature": ...}}``. Chosen over "skipped" because a
      declared `tables.json` genuinely could not be applied, which is worth
      surfacing distinctly from "there was nothing to apply".
    - Otherwise ``{"status": "applied", "created": [table, ...],
      "columns_added": {table: [col, ...]}, "type_conflict": {table:
      {"conflicts": [...], "removals": [...]}}, "invalid": {table: {"code":
      ..., "detail": {...}}}, "metadata_updated": [table, ...], "unchanged":
      [table, ...]}`` — one entry per table, in exactly one of the six
      buckets (`metadata_updated` = same columns, but the description and/or
      primary key changed and was applied). A table whose file
      declaration removed columns relative to the stored schema lands in
      `type_conflict` with `conflicts: []` and a non-empty `removals` (never
      applied — evolution stays additive-only per `tables.diff_schema`); that
      `removals` list is the "removed_in_file" signal callers read.

    Also applies an optional top-level `data_packages` key (issue #2554) —
    the data package(s) this app declares it's built on — into the registry
    row's `data_package_ids` column, via `tables.parse_data_package_ids`.
    Absent key: no-op, leaving whatever was recorded before. Present but
    wrong shape: the same `{"status": "error", "error":
    "tables_file_invalid_shape", ...}` as any other malformed part of the
    file. Present and well-formed on a DuckDB-backed instance (PG-only
    column): `{"status": "error", "error": "requires_postgres_backend", ...}`,
    same as `data_app_tables` above.
    """
    size = blob_size(repo_slug, ref, _TABLES_FILE)
    if size is None:
        return {"status": "skipped", "reason": "no_file"}
    if size > _TABLES_FILE_MAX_BYTES:
        # Distinct from "no file": the declarations exist but were refused,
        # which is worth telling the deployer (an oversized file otherwise
        # looks exactly like a missing one — every declaration silently
        # unapplied).
        logger.warning(
            "apply_tables_file: %s for %s@%s is %d bytes (max %d)",
            _TABLES_FILE,
            repo_slug,
            ref,
            size,
            _TABLES_FILE_MAX_BYTES,
        )
        return {
            "status": "error",
            "error": "tables_file_too_large",
            "detail": {"size_bytes": size, "max_bytes": _TABLES_FILE_MAX_BYTES},
        }
    raw = read_blob(repo_slug, ref, _TABLES_FILE, max_bytes=_TABLES_FILE_MAX_BYTES)
    if raw is None:
        # Raced a push that removed it, or the blob is not UTF-8 text.
        return {"status": "error", "error": "tables_file_unreadable", "detail": {}}

    try:
        declarations = tables.parse_tables_file(raw)
    except tables.SchemaError as exc:
        logger.warning(
            "apply_tables_file: agnes-config/tables.json for %s@%s is invalid: %s %s",
            repo_slug,
            ref,
            exc.code,
            exc.detail,
        )
        return {"status": "error", "error": exc.code, "detail": exc.detail}

    try:
        data_package_ids = tables.parse_data_package_ids(raw)
    except tables.SchemaError as exc:
        logger.warning(
            "apply_tables_file: agnes-config/tables.json for %s@%s has an invalid data_packages key: %s %s",
            repo_slug,
            ref,
            exc.code,
            exc.detail,
        )
        return {"status": "error", "error": exc.code, "detail": exc.detail}

    created: list[str] = []
    columns_added: dict[str, list[str]] = {}
    type_conflict: dict[str, dict] = {}
    invalid: dict[str, dict] = {}
    metadata_updated: list[str] = []
    unchanged: list[str] = []

    try:
        for table, declaration in declarations.items():
            if not isinstance(declaration, dict):
                invalid[table] = {"code": "tables_file_invalid_shape", "detail": {"type": type(declaration).__name__}}
                continue
            try:
                result = declare_table(
                    app_row, table, declaration, actor_id=actor_id, declared_via="repo", limits=limits
                )
            except tables.SchemaConflict as exc:
                type_conflict[table] = {"conflicts": exc.conflicts, "removals": exc.removals}
            except tables.SchemaError as exc:
                invalid[table] = {"code": exc.code, "detail": exc.detail}
            except TableIdTaken as exc:
                invalid[table] = {"code": "table_id_taken", "detail": {"view": exc.view}}
            except QuotaExceeded as exc:
                invalid[table] = {"code": exc.code, "detail": exc.detail}
            else:
                if result["created"]:
                    created.append(table)
                elif result["columns_added"]:
                    columns_added[table] = result["columns_added"]
                elif result.get("metadata_changed"):
                    metadata_updated.append(table)
                else:
                    unchanged.append(table)
    except RequiresPostgresBackend as exc:
        # Systemic, not per-table — every remaining table would fail the
        # same way, so short-circuit rather than repeat the same finding
        # once per declared table.
        logger.warning("apply_tables_file: %s@%s needs the Postgres app-state backend: %s", repo_slug, ref, exc)
        return {"status": "error", "error": "requires_postgres_backend", "detail": {"feature": exc.feature}}

    # data_packages: a top-level declaration, applied after the per-table
    # loop so a table-level Postgres refusal above (which would already have
    # returned) never leaves this half-applied. `None` means the file simply
    # didn't mention the key — leave whatever was recorded before untouched.
    data_packages_refused = False
    if data_package_ids is not None and not may_change_data_packages:
        from src.data_apps.packages import declared_package_ids_of

        if sorted(data_package_ids) != sorted(declared_package_ids_of(app_row)):
            data_package_ids = None
            data_packages_refused = True
    if data_package_ids is not None:
        try:
            data_apps_repo().set_data_package_ids(app_row["slug"], data_package_ids)
        except RequiresPostgresBackend as exc:
            logger.warning(
                "apply_tables_file: %s@%s declares data_packages but needs the Postgres app-state backend: %s",
                repo_slug,
                ref,
                exc,
            )
            return {"status": "error", "error": "requires_postgres_backend", "detail": {"feature": exc.feature}}
        # No interactive caller to confirm here (an unattended deploy) — the
        # sharing endpoint's confirm_broad_share guard only fires when a
        # caller shares AFTER packages are declared, so a deploy that
        # declares packages on an app ALREADY broadly shared in 'owner'
        # identity would otherwise reach the risky state silently. Can't
        # refuse the deploy (that would be a much bigger behavior change),
        # so at minimum make it visible in the audit trail (issue #2554).
        from src.data_apps.identity import data_identity_of
        from src.data_apps.packages import broad_share_risk, missing_package_grants, packages_with_row_policy

        try:
            # Same computation as `app.services.library_sharing.current_
            # share_group_ids` (not imported directly — that module sits in
            # the app/ layer, above src/), built from the same src/-only
            # primitives so the two never disagree about what "shared" means.
            from src.grant_scopes import group_ids_for_resource

            group_ids = group_ids_for_resource("data_app", app_row["slug"])
        except Exception:  # noqa: BLE001 - a missing grant lookup shouldn't fail the deploy
            group_ids = []
        if broad_share_risk(data_package_ids, data_identity_of(app_row), group_ids):
            try:
                rls_package_ids = packages_with_row_policy(data_package_ids)
            except Exception:  # noqa: BLE001
                rls_package_ids = []
            log_safe(
                user_id=actor_id,
                action="data_app.broad_share_risk_on_deploy",
                resource=f"data_app:{app_row['slug']}",
                params={
                    "data_package_ids": data_package_ids,
                    "group_ids": group_ids,
                    "rls_package_ids": rls_package_ids,
                },
            )
        # Independent of identity (an app queries real package tables either
        # way — `missing_package_grants`'s own docstring): a viewer-mode app
        # declaring a package its existing audience has no grant on is
        # exactly as unreachable-for-them as an owner-mode one, but the
        # check above never fires in viewer mode (`broad_share_risk` is
        # `False` there by design). Same unattended-deploy reasoning as
        # above: can't block, so make it visible (Devin Review on #2599,
        # round 5).
        missing = missing_package_grants(data_package_ids, group_ids)
        if missing:
            log_safe(
                user_id=actor_id,
                action="data_app.missing_package_grant_on_deploy",
                resource=f"data_app:{app_row['slug']}",
                params={"missing_package_grants": missing},
            )

    log_safe(
        user_id=actor_id,
        action="data_app.tables_apply",
        resource=f"data_app:{app_row['slug']}",
        params={
            "created": len(created),
            "columns_added": len(columns_added),
            "type_conflict": len(type_conflict),
            "invalid": len(invalid),
            "metadata_updated": len(metadata_updated),
            "unchanged": len(unchanged),
            "data_package_ids_applied": data_package_ids is not None,
        },
    )
    result = {
        "status": "applied",
        "created": created,
        "columns_added": columns_added,
        "type_conflict": type_conflict,
        "invalid": invalid,
        "metadata_updated": metadata_updated,
        "unchanged": unchanged,
    }
    if data_packages_refused:
        result["data_packages_refused"] = "collaborator_cannot_change_data_packages"
    return result


def purge_all_for_app(app_row: dict, actor_id: str, *, limits: TableLimits) -> list[str]:
    """Tear down every table this app declared (draft teardown / app delete).

    Per-table best-effort: one table's `delete_table` failure is logged and
    skipped rather than aborting the rest — mirrors `reap_idle_data_apps`'s
    per-row try/except (`app/api/data_apps.py`). Returns the view names that
    were actually deleted. `limits` is accepted for signature symmetry with
    every other entry point in this module; deletion has no configurable cap
    to apply.
    """
    deleted: list[str] = []
    for row in data_app_tables_repo().list_for_app(app_row["id"]):
        try:
            delete_table(app_row["id"], row["table_name"], actor_id=actor_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "purge_all_for_app: failed to delete table %r for app %s: %s",
                row["table_name"],
                app_row.get("slug"),
                exc,
            )
            continue
        deleted.append(row["view_name"])
    return deleted
