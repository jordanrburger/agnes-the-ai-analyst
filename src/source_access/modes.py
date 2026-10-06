from __future__ import annotations

import contextlib
import contextvars
import logging
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from src.source_access.refusals import EnforcementUnresolvable

logger = logging.getLogger(__name__)

EnforcementMode = Literal["service", "passthrough"]

VALID_MODES: tuple[str, ...] = ("service", "passthrough")

TABLE_MODE_INPUTS: tuple[str, ...] = ("inherit", "service", "passthrough")

INHERIT = "inherit"

DUCKLAKE_FILE_CATALOG_HINT = (
    "BigQuery passthrough is not available while the DuckLake analytics catalog is a DuckDB file: "
    "its reader shares one connection with the writer, which holds the service identity. "
    "Move the DuckLake catalog to Postgres (ducklake.catalog_dsn), or keep BigQuery enforcement on service."
)

MATERIALIZED_BLOCK_HINT = (
    "Passthrough forbids a server-side copy of BigQuery data. Unregister these materialized tables, "
    "re-register them as remote, or give them a 'service' override, then switch the mode."
)

WIDEN_HINT = (
    "This change makes these BigQuery tables read with the connection's service identity instead of each "
    "person's own Google access, so people may see rows and columns BigQuery denies them. "
    "Resend with confirm_widen=true to apply it."
)

CHANGE_IN_PROGRESS_HINT = (
    "Another change to BigQuery access is being saved right now. Retry in a moment; nothing was changed."
)

LOCAL_COPY_HINT = (
    "This BigQuery table reads as each person (passthrough): Agnes keeps no shared or materialized copy. "
    "Register it with query_mode='remote', or set its enforcement_mode to 'service'."
)


def normalize_mode(value: object) -> str | None:
    if isinstance(value, str) and value.strip().lower() in VALID_MODES:
        return value.strip().lower()
    return None


def _is_unset(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _stored_mode(value: object, *, what: str) -> str | None:
    if _is_unset(value):
        return None
    normalized = normalize_mode(value)
    if normalized is not None:
        return normalized
    logger.error(
        "bigquery enforcement_mode %r on %s is not one of %s; its tables are refused until an admin fixes it",
        value,
        what,
        VALID_MODES,
    )
    raise EnforcementUnresolvable("invalid_stored_mode")


def is_bigquery_row(row: Mapping[str, Any] | None) -> bool:
    return bool(row) and str((row or {}).get("source_type") or "").strip().lower() == "bigquery"


def connection_enforcement_mode(conn_row: Mapping[str, Any] | None) -> str:
    if conn_row is None:
        return "service"
    config = conn_row.get("config")
    if config is None:
        return "service"
    what = f"connection {conn_row.get('id')!r}"
    if not isinstance(config, Mapping):
        logger.error("bigquery %s has an unreadable config; its tables are refused until an admin fixes it", what)
        raise EnforcementUnresolvable("invalid_stored_mode")
    return _stored_mode(config.get("enforcement_mode"), what=what) or "service"


def table_enforcement_override(row: Mapping[str, Any]) -> str | None:
    value = row.get("enforcement_mode")
    if isinstance(value, str) and value.strip().lower() == INHERIT:
        return None
    return _stored_mode(value, what=f"table {row.get('id')!r}")


@dataclass(frozen=True)
class ConnectionView:
    by_id: Mapping[str, Mapping[str, Any]]
    default: Mapping[str, Any] | None


def mode_in_view(row: Mapping[str, Any], view: ConnectionView) -> str:
    if not is_bigquery_row(row):
        return "service"
    override = table_enforcement_override(row)
    if override is not None:
        return override
    connection_id = row.get("connection_id")
    if not connection_id:
        return connection_enforcement_mode(view.default)
    conn = view.by_id.get(str(connection_id))
    if conn is None:
        logger.error(
            "bigquery table %r is pinned to connection %r, which is not a BigQuery connection; it is refused "
            "until an admin fixes it",
            row.get("id"),
            connection_id,
        )
        raise EnforcementUnresolvable("connection_not_bigquery")
    return connection_enforcement_mode(conn)


PhysicalTarget = tuple[str | None, str, str]
SharedTargets = dict[tuple[str, str], dict[str | None, frozenset[str]]]


def physical_target(row: Mapping[str, Any], default_project: str | None) -> PhysicalTarget | None:
    if not is_bigquery_row(row) or (row.get("query_mode") or "") == "materialized":
        return None
    from connectors.bigquery.access import bq_row_target

    dataset, table, project = bq_row_target(dict(row))
    if not (dataset and table):
        return None
    resolved = str(project or default_project or "").lower() or None
    return (resolved, str(dataset).lower(), str(table).lower())


def passthrough_physical_targets(
    rows: Iterable[Mapping[str, Any]], own_mode: Any, default_project: str | None
) -> SharedTargets:
    targets: dict[tuple[str, str], dict[str | None, set[str]]] = {}
    for row in rows:
        if own_mode(row) != "passthrough":
            continue
        target = physical_target(row, default_project)
        if target is not None:
            project, dataset, table = target
            targets.setdefault((dataset, table), {}).setdefault(project, set()).add(str(row.get("id")))
    return {key: {p: frozenset(ids) for p, ids in by_project.items()} for key, by_project in targets.items()}


def shared_passthrough_ids(
    row: Mapping[str, Any],
    shared: Mapping[tuple[str, str], Mapping[str | None, frozenset[str]]],
    default_project: str | None,
) -> set[str]:
    target = physical_target(row, default_project)
    if target is None:
        return set()
    project, dataset, table = target
    found: set[str] = set()
    for other, ids in shared.get((dataset, table), {}).items():
        if project is None or other is None or other == project:
            found |= ids
    return found - {str(row.get("id"))}


def shares_passthrough_target(
    row: Mapping[str, Any],
    shared: Mapping[tuple[str, str], Mapping[str | None, frozenset[str]]],
    default_project: str | None,
) -> bool:
    return bool(shared_passthrough_ids(row, shared, default_project))


@dataclass(frozen=True)
class _Resolution:
    modes: Mapping[str, str]
    unresolved: Mapping[str, str]
    passthrough_targets: SharedTargets
    unresolved_targets: SharedTargets


def _resolve(rows: Iterable[Mapping[str, Any]], view: ConnectionView, default_project: str | None) -> _Resolution:
    rows = [r for r in rows if is_bigquery_row(r)]
    own: dict[str, str] = {}
    unresolved: dict[str, str] = {}
    for row in rows:
        try:
            own[str(row.get("id"))] = mode_in_view(row, view)
        except EnforcementUnresolvable as exc:
            unresolved[str(row.get("id"))] = exc.cause
    passthrough_targets = passthrough_physical_targets(rows, lambda r: own.get(str(r.get("id"))), default_project)
    unresolved_targets = passthrough_physical_targets(
        rows, lambda r: "passthrough" if str(r.get("id")) in unresolved else None, default_project
    )
    modes: dict[str, str] = {}
    spread: dict[str, str] = {}
    for row in rows:
        rid = str(row.get("id"))
        if rid in unresolved:
            continue
        if own[rid] == "passthrough" or shares_passthrough_target(row, passthrough_targets, default_project):
            modes[rid] = "passthrough"
            continue
        blocked = sorted(shared_passthrough_ids(row, unresolved_targets, default_project))
        if blocked:
            spread[rid] = unresolved[blocked[0]]
            continue
        modes[rid] = own[rid]
    return _Resolution(
        modes=modes,
        unresolved={**unresolved, **spread},
        passthrough_targets=passthrough_targets,
        unresolved_targets=unresolved_targets,
    )


def registry_modes(
    rows: Iterable[Mapping[str, Any]], view: ConnectionView, default_project: str | None
) -> dict[str, str | None]:
    rows = [r for r in rows if is_bigquery_row(r)]
    resolution = _resolve(rows, view, default_project)
    return {str(r.get("id")): resolution.modes.get(str(r.get("id"))) for r in rows}


@dataclass(frozen=True)
class SnapshotKey:
    epoch: tuple[str, int]
    instance: tuple[str, str, str]


class EnforcementSnapshot:
    def __init__(
        self,
        rows: Iterable[Mapping[str, Any]],
        view: ConnectionView,
        *,
        default_project: str | None,
        key: SnapshotKey | None = None,
    ) -> None:
        self.rows: tuple[Mapping[str, Any], ...] = tuple(r for r in rows if is_bigquery_row(r))
        self.view = view
        self.default_project = default_project
        self.key = key
        self._by_id = {str(r.get("id")): r for r in self.rows}
        self._resolution: _Resolution | None = None
        self._lock = threading.Lock()
        self._stored_gate: Any = None

    @property
    def empty(self) -> bool:
        return not self.rows and not self.view.by_id

    def resolution(self) -> _Resolution:
        if self._resolution is None:
            self._resolution = _resolve(self.rows, self.view, self.default_project)
        return self._resolution

    def stored_row(self, table_id: object) -> Mapping[str, Any] | None:
        return self._by_id.get(str(table_id))

    def mode(self, row: Mapping[str, Any]) -> str:
        if not is_bigquery_row(row):
            return "service"
        rid = str(row.get("id"))
        if rid not in self._by_id:
            return self.mode_as_if(row)
        resolution = self.resolution()
        if rid in resolution.unresolved:
            raise EnforcementUnresolvable(resolution.unresolved[rid])
        return resolution.modes[rid]

    def mode_as_if(self, row: Mapping[str, Any]) -> str:
        if not is_bigquery_row(row):
            return "service"
        own = mode_in_view(row, self.view)
        if own == "passthrough" or physical_target(row, None) is None:
            return own
        resolution = self.resolution()
        if shares_passthrough_target(row, resolution.passthrough_targets, self.default_project):
            return "passthrough"
        blocked = sorted(shared_passthrough_ids(row, resolution.unresolved_targets, self.default_project))
        if blocked:
            raise EnforcementUnresolvable(resolution.unresolved.get(blocked[0], "invalid_stored_mode"))
        return own

    def is_protected(self, row: Mapping[str, Any] | None) -> bool:
        if not is_bigquery_row(row):
            return False
        try:
            return self.mode(row or {}) == "passthrough"
        except EnforcementUnresolvable:
            return True

    def protected_rows(self) -> list[Mapping[str, Any]]:
        resolution = self.resolution()
        return [
            r
            for r in self.rows
            if resolution.modes.get(str(r.get("id"))) == "passthrough" or str(r.get("id")) in resolution.unresolved
        ]

    def any_passthrough(self) -> bool:
        resolution = self.resolution()
        if any(m == "passthrough" for m in resolution.modes.values()):
            return True
        unresolved_connection: str | None = None
        for conn in self.view.by_id.values():
            try:
                if connection_enforcement_mode(conn) == "passthrough":
                    return True
            except EnforcementUnresolvable as exc:
                unresolved_connection = exc.cause
        if resolution.unresolved:
            raise EnforcementUnresolvable(next(iter(sorted(resolution.unresolved.values()))))
        if unresolved_connection is not None:
            raise EnforcementUnresolvable(unresolved_connection)
        return False

    def stored_gate(self) -> Any:
        with self._lock:
            if self._stored_gate is None:
                from src.source_access.stored_results import StoredResultGate

                self._stored_gate = StoredResultGate(
                    self.rows, resolver=ModeResolver(self), default_project=self.default_project
                )
            return self._stored_gate


_REQUEST_MEMO_SECONDS = 5.0


class _RequestMemo:
    __slots__ = ("at", "snapshot")

    def __init__(self) -> None:
        self.snapshot: EnforcementSnapshot | None = None
        self.at = 0.0


_REQUEST_SNAPSHOT: contextvars.ContextVar[_RequestMemo | None] = contextvars.ContextVar(
    "bigquery_enforcement_snapshot", default=None
)
_CACHE_LOCK = threading.Lock()
_CACHED: list[EnforcementSnapshot | None] = [None]
_LAST_LOADED: list[EnforcementSnapshot | None] = [None]


@contextlib.contextmanager
def enforcement_snapshot_scope() -> Iterator[None]:
    token = _REQUEST_SNAPSHOT.set(_RequestMemo())
    try:
        yield
    finally:
        _REQUEST_SNAPSHOT.reset(token)


def forget_request_snapshot() -> None:
    memo = _REQUEST_SNAPSHOT.get()
    if memo is not None:
        memo.snapshot = None


def reset_enforcement_cache() -> None:
    with _CACHE_LOCK:
        _CACHED[0] = None
        _LAST_LOADED[0] = None


def last_loaded_snapshot() -> EnforcementSnapshot | None:
    return _LAST_LOADED[0]


def _use_pg() -> bool:
    from src.repositories import use_pg

    return bool(use_pg())


def _instance_inputs() -> tuple[str, str, str]:
    try:
        from connectors.bigquery.access import bigquery_project_inputs

        return bigquery_project_inputs()
    except Exception:
        logger.exception("bigquery enforcement: instance config unreadable")
        raise EnforcementUnresolvable("project_unresolvable") from None


def _default_project(default_row: Mapping[str, Any] | None, instance: tuple[str, str, str]) -> str | None:
    _env_project, project, billing = instance
    try:
        from connectors.bigquery.access import bq_projects_for_default_connection

        projects = bq_projects_for_default_connection(
            dict(default_row) if default_row is not None else None,
            {"project": project, "billing_project": billing},
        )
    except Exception:
        logger.exception("bigquery data project unresolvable")
        raise EnforcementUnresolvable("project_unresolvable") from None
    return (str(projects.data or "") or None) if projects is not None else None


def load_snapshot(*, between: Any = None) -> EnforcementSnapshot:
    instance = _instance_inputs()
    epoch: tuple[str, int] | None = None
    if _use_pg():
        from src.repositories import source_enforcement_snapshot_repo

        try:
            inputs = source_enforcement_snapshot_repo().load(between=between)
        except Exception:
            logger.exception("bigquery enforcement: registry and connections unreadable")
            raise EnforcementUnresolvable("registry_unreadable") from None
        rows, connections, default, epoch = inputs.rows, inputs.connections, inputs.default, inputs.epoch
    else:
        from src.repositories import source_connections_repo, table_registry_repo

        try:
            rows = table_registry_repo().list_by_source("bigquery")
        except Exception:
            logger.exception("bigquery enforcement: registry unreadable")
            raise EnforcementUnresolvable("registry_unreadable") from None
        try:
            repo = source_connections_repo()
            connections = repo.list(source_type="bigquery")
            default = repo.get_default("bigquery")
        except Exception:
            logger.exception("bigquery enforcement: connections unreadable")
            raise EnforcementUnresolvable("connections_unreadable") from None
    view = ConnectionView(by_id={str(c["id"]): c for c in connections}, default=default)
    snapshot = EnforcementSnapshot(
        rows,
        view,
        default_project=_default_project(default, instance),
        key=SnapshotKey(epoch=epoch, instance=instance) if epoch is not None else None,
    )
    with _CACHE_LOCK:
        _LAST_LOADED[0] = snapshot
        if snapshot.key is not None:
            _CACHED[0] = snapshot
    return snapshot


def _validated_snapshot() -> EnforcementSnapshot:
    if not _use_pg():
        return load_snapshot()
    from src.repositories import source_enforcement_snapshot_repo

    instance = _instance_inputs()
    try:
        epoch = source_enforcement_snapshot_repo().epoch()
    except Exception:
        logger.exception("bigquery enforcement: epoch unreadable")
        raise EnforcementUnresolvable("registry_unreadable") from None
    cached = _CACHED[0]
    if epoch is not None and cached is not None and cached.key == SnapshotKey(epoch=epoch, instance=instance):
        return cached
    return load_snapshot()


def current_snapshot() -> EnforcementSnapshot:
    memo = _REQUEST_SNAPSHOT.get()
    if memo is not None and memo.snapshot is not None and time.monotonic() - memo.at < _REQUEST_MEMO_SECONDS:
        return memo.snapshot
    snapshot = _validated_snapshot()
    if memo is not None:
        memo.snapshot, memo.at = snapshot, time.monotonic()
    return snapshot


def effective_enforcement_mode(row: Mapping[str, Any]) -> str:
    if not is_bigquery_row(row):
        return "service"
    return current_snapshot().mode(row)


def effective_modes_for(
    rows: Iterable[Mapping[str, Any]], *, as_if_inherit: bool = False
) -> tuple[dict[str, str | None], dict[str, str]]:
    rows = list(rows)
    modes: dict[str, str | None] = {}
    errors: dict[str, str] = {}
    bigquery = [r for r in rows if is_bigquery_row(r)]
    for row in rows:
        modes[str(row.get("id"))] = None
    if not bigquery:
        return modes, errors
    try:
        snapshot = current_snapshot()
    except EnforcementUnresolvable as exc:
        return modes, {str(r.get("id")): exc.cause for r in bigquery}
    for row in bigquery:
        rid = str(row.get("id"))
        try:
            modes[rid] = snapshot.mode_as_if({**row, "enforcement_mode": None}) if as_if_inherit else snapshot.mode(row)
        except EnforcementUnresolvable as exc:
            errors[rid] = exc.cause
    return modes, errors


def default_data_project() -> str | None:
    return current_snapshot().default_project


def any_bigquery_passthrough() -> bool:
    return current_snapshot().any_passthrough()


def passthrough_siblings(snapshot: EnforcementSnapshot | None = None) -> dict[str, list[str]]:
    snapshot = snapshot or current_snapshot()
    resolution = snapshot.resolution()
    shared = {**resolution.passthrough_targets}
    return {
        str(r.get("id")): sorted(shared_passthrough_ids(r, shared, snapshot.default_project)) for r in snapshot.rows
    }


class ModeResolver:
    def __init__(self, snapshot: EnforcementSnapshot | None = None) -> None:
        if snapshot is not None and not isinstance(snapshot, EnforcementSnapshot):
            raise TypeError("ModeResolver resolves modes from one EnforcementSnapshot")
        self.snapshot = snapshot if snapshot is not None else current_snapshot()

    @property
    def default_project(self) -> str | None:
        return self.snapshot.default_project

    def mode(self, row: Mapping[str, Any]) -> str:
        return self.snapshot.mode(row)

    def is_passthrough(self, row: Mapping[str, Any] | None) -> bool:
        return bool(row) and self.mode(row or {}) == "passthrough"

    def is_protected(self, row: Mapping[str, Any] | None) -> bool:
        return self.snapshot.is_protected(row)

    def classify(self, rows: Iterable[Mapping[str, Any]]) -> str | None:
        found = {self.mode(r) for r in rows if is_bigquery_row(r)}
        if not found:
            return None
        if len(found) > 1:
            return "mixed"
        return found.pop()


@dataclass(frozen=True)
class BigQueryReadPosture:
    service_attach: bool
    any_passthrough: bool
    protection: Any
    resolved: bool = True


def bigquery_read_posture(snapshot: EnforcementSnapshot | None = None) -> BigQueryReadPosture:
    from src.source_access.read_guard import PassthroughProtection

    snapshot = snapshot or current_snapshot()
    if snapshot.empty:
        return BigQueryReadPosture(service_attach=True, any_passthrough=False, protection=PassthroughProtection())
    resolution = snapshot.resolution()
    protected = snapshot.protected_rows()
    service_remote = any(
        resolution.modes.get(str(r.get("id"))) == "service" and (r.get("query_mode") or "") == "remote"
        for r in snapshot.rows
    )
    return BigQueryReadPosture(
        service_attach=service_remote or not protected,
        any_passthrough=bool(protected),
        protection=PassthroughProtection.for_rows(protected, withheld=_withheld_stored_rows(snapshot, protected)),
    )


def unresolvable_read_posture() -> BigQueryReadPosture:
    from src.source_access.read_guard import PassthroughProtection

    fallback = last_loaded_snapshot()
    return BigQueryReadPosture(
        service_attach=False,
        any_passthrough=True,
        protection=PassthroughProtection.unresolvable(fallback.rows if fallback is not None else ()),
        resolved=False,
    )


def _withheld_stored_rows(snapshot: EnforcementSnapshot, protected: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    if not protected:
        return []
    from src.source_access.stored_results import StoredResultGate

    protected_ids = {str(r.get("id")) for r in protected}
    gate = StoredResultGate(
        snapshot.rows, resolver=_FixedModes(protected_ids), default_project=snapshot.default_project
    )
    return [r for r in snapshot.rows if str(r.get("id")) not in protected_ids and gate.materialized_input_withheld(r)]


_EXTRACT_VIEW_MODES = frozenset({"remote", "materialized"})


def readable_extract_views(snapshot: EnforcementSnapshot | None = None) -> frozenset[str]:
    from src.source_access.read_guard import PassthroughProtection

    snapshot = snapshot or current_snapshot()
    protected = snapshot.protected_rows()
    withheld = _withheld_stored_rows(snapshot, protected)
    closed_ids = {str(r.get("id")) for r in [*protected, *withheld]}
    views = {
        str(r.get("name")).lower()
        for r in snapshot.rows
        if r.get("name") and str(r.get("id")) not in closed_ids and (r.get("query_mode") or "") in _EXTRACT_VIEW_MODES
    }
    closed = PassthroughProtection.for_rows(protected, withheld=withheld)
    return frozenset(views - closed.names - closed.ids)


class _FixedModes:
    def __init__(self, passthrough_ids: set[str]) -> None:
        self._passthrough = passthrough_ids

    def is_passthrough(self, row: Mapping[str, Any] | None) -> bool:
        return str((row or {}).get("id")) in self._passthrough

    is_protected = is_passthrough


def ducklake_file_catalog_active() -> bool:
    from src import analytics_backend as ab

    try:
        if ab.analytics_backend() != "ducklake":
            return False
    except ValueError:
        return False
    return not ab.is_postgres_dsn(ab.ducklake_catalog_dsn())


def _http_error(status_code: int, detail: object) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=status_code, detail=detail)


def parse_connection_mode_input(value: object) -> str | None:
    if _is_unset(value):
        return None
    normalized = normalize_mode(value)
    if normalized is None:
        raise _http_error(422, "config.enforcement_mode must be 'service' or 'passthrough'")
    return normalized


def parse_table_mode_input(value: object) -> str | None:
    if _is_unset(value):
        return None
    if isinstance(value, str) and value.strip().lower() == INHERIT:
        return None
    normalized = normalize_mode(value)
    if normalized is None:
        raise _http_error(422, "enforcement_mode must be 'inherit', 'service' or 'passthrough'")
    return normalized


def _refuse_passthrough(rows: Iterable[Mapping[str, Any]], *, setting_passthrough: bool) -> None:
    rows = list(rows)
    if not rows and not setting_passthrough:
        return
    if ducklake_file_catalog_active():
        raise _http_error(
            409,
            {
                "reason": "passthrough_blocked_by_ducklake_file_catalog",
                "connection": "bigquery",
                "hint": DUCKLAKE_FILE_CATALOG_HINT,
            },
        )
    materialized = sorted(str(r.get("id")) for r in rows if (r.get("query_mode") or "") == "materialized")
    if materialized:
        raise _http_error(
            409,
            {
                "reason": "passthrough_blocked_by_materialized",
                "connection": "bigquery",
                "tables": materialized,
                "hint": MATERIALIZED_BLOCK_HINT,
            },
        )


def _view_with(view: ConnectionView, conn_row: Mapping[str, Any], *, make_default: bool | None) -> ConnectionView:
    conn_id = str(conn_row["id"])
    by_id = {**view.by_id, conn_id: conn_row}
    current_default_id = str(view.default["id"]) if view.default else None
    if make_default is True:
        default: Mapping[str, Any] | None = conn_row
    elif current_default_id == conn_id:
        default = None if make_default is False else conn_row
    else:
        default = view.default
    return ConnectionView(by_id=by_id, default=default)


@dataclass(frozen=True)
class ConnectionModeChange:
    mode_before: str | None
    mode_after: str | None
    tables_widened: int
    mode_before_error: str | None = None

    def audit_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self.mode_before_error is not None:
            params["enforcement_mode"] = {
                "before": None,
                "before_error": self.mode_before_error,
                "after": self.mode_after,
            }
        elif self.mode_before != self.mode_after:
            params["enforcement_mode"] = {"before": self.mode_before, "after": self.mode_after}
        if self.tables_widened:
            params["tables_widened"] = self.tables_widened
        return params


def _refuse_widening(widened: Iterable[Mapping[str, Any]], *, confirm_widen: bool) -> None:
    tables = sorted(str(r.get("id")) for r in widened)
    if not tables or confirm_widen:
        return
    raise _http_error(
        409,
        {
            "reason": "enforcement_mode_would_widen",
            "connection": "bigquery",
            "tables": tables,
            "hint": WIDEN_HINT,
        },
    )


def _configured_project(view: ConnectionView) -> tuple[str, str] | None:
    if view.default is None:
        return None
    return (str(view.default.get("id")), str((view.default.get("config") or {}).get("project") or "").strip())


@dataclass(frozen=True)
class _DataProject:
    project: str | None
    resolved: bool = True


def _data_project_for(default_row: Mapping[str, Any] | None, instance: Mapping[str, Any] | None) -> _DataProject:
    try:
        from connectors.bigquery.access import bq_projects_for_default_connection

        projects = bq_projects_for_default_connection(dict(default_row) if default_row is not None else None, instance)
    except Exception:
        logger.exception("bigquery data project after the change unresolvable; treating every shared table as widened")
        return _DataProject(None, resolved=False)
    return _DataProject((str(projects.data or "") or None) if projects is not None else None)


def _data_project_after(before: ConnectionView, after: ConnectionView, before_project: str | None) -> _DataProject:
    if _configured_project(before) == _configured_project(after):
        return _DataProject(before_project)
    return _data_project_for(after.default, None)


def _gate_modes(
    rows: list[Mapping[str, Any]],
    before: tuple[ConnectionView, str | None],
    after: tuple[ConnectionView, _DataProject],
    *,
    setting_passthrough: bool,
    confirm_widen: bool,
) -> list[Mapping[str, Any]]:
    before_view, before_project = before
    after_view, after_project = after
    old_modes = registry_modes(rows, before_view, before_project)
    new_modes = registry_modes(rows, after_view, after_project.project)
    modes = [(r, old_modes[str(r.get("id"))], new_modes[str(r.get("id"))]) for r in rows if is_bigquery_row(r)]
    flipped = [r for r, old, new in modes if old != "passthrough" and new == "passthrough"]
    if after_project.resolved:
        widened = [r for r, old, new in modes if _protected(old) and not _protected(new)]
    else:
        widened = [
            r for r, old, _ in modes if _protected(old) and not _protected(_gate_mode(mode_in_view, r, after_view)[0])
        ]
    _refuse_passthrough(flipped, setting_passthrough=setting_passthrough)
    _refuse_widening(widened, confirm_widen=confirm_widen)
    return widened


def _protected(mode: str | None) -> bool:
    return mode is None or mode == "passthrough"


def _gate_mode(resolve: Any, *args: Any) -> tuple[str | None, str | None]:
    try:
        return str(resolve(*args)), None
    except EnforcementUnresolvable as exc:
        return None, exc.cause


def _gate_view_change(
    snapshot: EnforcementSnapshot,
    after: ConnectionView,
    *,
    setting_passthrough: bool,
    confirm_widen: bool,
) -> list[Mapping[str, Any]]:
    before = snapshot.view
    default_project = snapshot.default_project
    return _gate_modes(
        list(snapshot.rows),
        (before, default_project),
        (after, _data_project_after(before, after, default_project)),
        setting_passthrough=setting_passthrough,
        confirm_widen=confirm_widen,
    )


def _instance_projects(
    before_bigquery: Mapping[str, Any], after_bigquery: Mapping[str, Any]
) -> tuple[_DataProject, _DataProject, bool]:
    before_project = _data_project_for(None, before_bigquery)
    after_project = _data_project_for(None, after_bigquery)
    unchanged = before_project.resolved and after_project.resolved and before_project == after_project
    return before_project, after_project, not unchanged


def instance_data_project_moves(before_bigquery: Mapping[str, Any], after_bigquery: Mapping[str, Any]) -> bool:
    return _instance_projects(before_bigquery, after_bigquery)[2]


def gate_instance_project_change(
    before_bigquery: Mapping[str, Any], after_bigquery: Mapping[str, Any], *, confirm_widen: bool
) -> int:
    before_project, after_project, moves = _instance_projects(before_bigquery, after_bigquery)
    if not moves:
        return 0
    snapshot = load_snapshot()
    view = snapshot.view
    if view.default is not None:
        return 0
    widened = _gate_modes(
        list(snapshot.rows),
        (view, before_project.project),
        (view, after_project),
        setting_passthrough=False,
        confirm_widen=confirm_widen,
    )
    return len(widened)


@contextlib.contextmanager
def enforcement_write_lease() -> Iterator[None]:
    from src.db_pg import BigQueryEnforcementLeaseBusy, bigquery_enforcement_lease

    with contextlib.ExitStack() as held:
        try:
            held.enter_context(bigquery_enforcement_lease())
        except BigQueryEnforcementLeaseBusy:
            raise change_in_progress_error() from None
        yield


def change_in_progress_error() -> Exception:
    return _http_error(
        409,
        {
            "reason": "enforcement_change_in_progress",
            "connection": "bigquery",
            "hint": CHANGE_IN_PROGRESS_HINT,
        },
    )


def passthrough_backend_available() -> bool:
    from src.repositories import use_pg

    return bool(use_pg())


def gate_connection_write(
    conn_row_after: Mapping[str, Any], *, make_default: bool | None, confirm_widen: bool = False
) -> ConnectionModeChange:
    snapshot = load_snapshot()
    before = snapshot.view
    after = _view_with(before, conn_row_after, make_default=make_default)
    previous = before.by_id.get(str(conn_row_after["id"]))
    mode_before, before_error = (
        _gate_mode(connection_enforcement_mode, previous) if previous is not None else (None, None)
    )
    mode_after = connection_enforcement_mode(conn_row_after)
    setting_passthrough = mode_after == "passthrough" and mode_before != "passthrough"
    if setting_passthrough and not passthrough_backend_available():
        from src.repositories import RequiresPostgresBackend

        raise RequiresPostgresBackend("BigQuery passthrough enforcement")
    widened = _gate_view_change(snapshot, after, setting_passthrough=setting_passthrough, confirm_widen=confirm_widen)
    return ConnectionModeChange(
        mode_before=mode_before,
        mode_after=mode_after,
        tables_widened=len(widened),
        mode_before_error=before_error,
    )


def gate_connection_delete(conn_row: Mapping[str, Any], *, confirm_widen: bool) -> ConnectionModeChange:
    snapshot = load_snapshot()
    before = snapshot.view
    conn_id = str(conn_row["id"])
    after = ConnectionView(
        by_id={k: v for k, v in before.by_id.items() if k != conn_id},
        default=None if before.default is not None and str(before.default["id"]) == conn_id else before.default,
    )
    widened = _gate_view_change(snapshot, after, setting_passthrough=False, confirm_widen=confirm_widen)
    mode_before, before_error = _gate_mode(connection_enforcement_mode, conn_row)
    return ConnectionModeChange(
        mode_before=mode_before,
        mode_after=None,
        tables_widened=len(widened),
        mode_before_error=before_error,
    )


@dataclass(frozen=True)
class TableModeChange:
    widened: tuple[str, ...] = ()
    before_error: str | None = None

    def audit_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self.widened:
            params.update(tables_widened=len(self.widened), widened_tables=list(self.widened))
        if self.before_error is not None:
            params["enforcement_mode_before_error"] = self.before_error
        return params


def _registry_with(
    rows: list[Mapping[str, Any]], table_id: str, row: Mapping[str, Any] | None
) -> list[Mapping[str, Any]]:
    kept = [r for r in rows if str(r.get("id")) != table_id]
    return [*kept, row] if is_bigquery_row(row) else kept


def gate_table_change(
    before_row: Mapping[str, Any] | None, after_row: Mapping[str, Any] | None, *, confirm_widen: bool = False
) -> TableModeChange:
    if not (is_bigquery_row(before_row) or is_bigquery_row(after_row)):
        return TableModeChange()
    table_id = str((after_row or before_row or {}).get("id"))
    snapshot = load_snapshot()
    view = snapshot.view
    rows = list(snapshot.rows)
    before_rows = _registry_with(rows, table_id, before_row)
    after_rows = _registry_with(rows, table_id, after_row)
    default_project = snapshot.default_project
    before = registry_modes(before_rows, view, default_project)
    after = registry_modes(after_rows, view, default_project)
    flipped = [
        r
        for r in after_rows
        if after[str(r.get("id"))] == "passthrough" and before.get(str(r.get("id"))) != "passthrough"
    ]
    _refuse_passthrough(flipped, setting_passthrough=bool(flipped))
    widened = [
        r for r in before_rows if _protected(before[str(r.get("id"))]) and after.get(str(r.get("id"))) == "service"
    ]
    _refuse_widening(widened, confirm_widen=confirm_widen)
    before_error = _gate_mode(mode_in_view, before_row, view)[1] if is_bigquery_row(before_row) else None
    return TableModeChange(widened=tuple(sorted(str(r.get("id")) for r in widened)), before_error=before_error)


def refuse_local_copy(row: Mapping[str, Any]) -> None:
    if not is_bigquery_row(row) or (row.get("query_mode") or "") != "materialized":
        return
    if effective_enforcement_mode(row) != "passthrough":
        return
    from src.source_access.refusals import SourceAccessRefusal

    raise SourceAccessRefusal("local_copy_forbidden", connection="bigquery", status_code=409, hint=LOCAL_COPY_HINT)
