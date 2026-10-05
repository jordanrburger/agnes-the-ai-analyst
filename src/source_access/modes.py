from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Literal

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
        "bigquery enforcement_mode %r on %s is not one of %s; treating as 'passthrough' (fail closed)",
        value,
        what,
        VALID_MODES,
    )
    return "passthrough"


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
        logger.error("bigquery connection %s has an unreadable config; treating as 'passthrough' (fail closed)", what)
        return "passthrough"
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


def load_connection_view() -> ConnectionView:
    from src.repositories import source_connections_repo

    repo = source_connections_repo()
    rows = repo.list(source_type="bigquery")
    return ConnectionView(by_id={str(r["id"]): r for r in rows}, default=repo.get_default("bigquery"))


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
            "bigquery table %r is pinned to connection %r, which is not a BigQuery connection; treating as "
            "'passthrough' (fail closed)",
            row.get("id"),
            connection_id,
        )
        return "passthrough"
    return connection_enforcement_mode(conn)


def effective_enforcement_mode(row: Mapping[str, Any]) -> str:
    if not is_bigquery_row(row):
        return "service"
    override = table_enforcement_override(row)
    if override is not None:
        return override if override == "passthrough" else ModeResolver().mode(row)
    from src.repositories import source_connections_repo

    connection_id = row.get("connection_id")
    try:
        repo = source_connections_repo()
        conn = repo.get(connection_id) if connection_id else repo.get_default("bigquery")
    except Exception:
        logger.exception(
            "bigquery enforcement mode of table %r: connection unreadable; treating as 'passthrough' (fail closed)",
            row.get("id"),
        )
        return "passthrough"
    if connection_id and (conn is None or str(conn.get("source_type") or "").strip().lower() != "bigquery"):
        logger.error(
            "bigquery table %r is pinned to connection %r, which is not a BigQuery connection; treating as "
            "'passthrough' (fail closed)",
            row.get("id"),
            connection_id,
        )
        return "passthrough"
    own = connection_enforcement_mode(conn)
    if own == "passthrough" or physical_target(row, "") is None:
        return own
    return ModeResolver().mode(row)


def effective_modes_for(rows: Iterable[Mapping[str, Any]]) -> dict[str, str | None]:
    rows = list(rows)
    resolver = ModeResolver()
    return {str(r.get("id")): (resolver.mode(r) if is_bigquery_row(r) else None) for r in rows}


def any_bigquery_passthrough() -> bool:
    from src.repositories import table_registry_repo

    try:
        view = load_connection_view()
        rows = table_registry_repo().list_by_source("bigquery")
    except Exception:
        logger.exception(
            "bigquery enforcement modes: registry or connections unreadable; treating as 'passthrough' (fail closed)"
        )
        return True
    if any(connection_enforcement_mode(c) == "passthrough" for c in view.by_id.values()):
        return True
    return any(mode_in_view(r, view) == "passthrough" for r in rows)


def default_data_project() -> str | None:
    try:
        from connectors.bigquery.access import bigquery_data_project

        return bigquery_data_project() or None
    except Exception:
        logger.exception("bigquery data project unresolvable; matching physical targets on dataset and table alone")
        return None


PhysicalTarget = tuple[str | None, str, str]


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
) -> dict[tuple[str, str], dict[str | None, frozenset[str]]]:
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


def passthrough_siblings() -> dict[str, list[str]]:
    from src.repositories import table_registry_repo

    view = load_connection_view()
    rows = [r for r in table_registry_repo().list_by_source("bigquery") if is_bigquery_row(r)]
    default_project = default_data_project()
    shared = passthrough_physical_targets(rows, lambda r: mode_in_view(r, view), default_project)
    return {str(r.get("id")): sorted(shared_passthrough_ids(r, shared, default_project)) for r in rows}


class ModeResolver:
    def __init__(self) -> None:
        self._view: ConnectionView | None = None
        self._loaded = False
        self._shared: dict[tuple[str, str], dict[str | None, frozenset[str]]] | None = None
        self._shared_loaded = False
        self._default_project: str | None = None

    def _connections(self) -> ConnectionView | None:
        if not self._loaded:
            self._loaded = True
            try:
                self._view = load_connection_view()
            except Exception:
                logger.exception(
                    "bigquery enforcement modes: connections unreadable; treating as 'passthrough' (fail closed)"
                )
                self._view = None
        return self._view

    def own_mode(self, row: Mapping[str, Any]) -> str:
        if not is_bigquery_row(row):
            return "service"
        override = table_enforcement_override(row)
        if override is not None:
            return override
        view = self._connections()
        if view is None:
            return "passthrough"
        return mode_in_view(row, view)

    def _passthrough_targets(self) -> dict[tuple[str, str], dict[str | None, frozenset[str]]] | None:
        if not self._shared_loaded:
            self._shared_loaded = True
            from src.repositories import table_registry_repo

            try:
                rows = table_registry_repo().list_by_source("bigquery")
            except Exception:
                logger.exception(
                    "bigquery enforcement modes: registry unreadable; treating as 'passthrough' (fail closed)"
                )
                self._shared = None
                return None
            self._default_project = default_data_project()
            self._shared = passthrough_physical_targets(rows, self.own_mode, self._default_project)
        return self._shared

    def mode(self, row: Mapping[str, Any]) -> str:
        own = self.own_mode(row)
        if own == "passthrough" or physical_target(row, None) is None:
            return own
        shared = self._passthrough_targets()
        if shared is None:
            return "passthrough"
        return "passthrough" if shares_passthrough_target(row, shared, self._default_project) else own

    def is_passthrough(self, row: Mapping[str, Any] | None) -> bool:
        return bool(row) and self.mode(row or {}) == "passthrough"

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


def bigquery_read_posture() -> BigQueryReadPosture:
    from src.repositories import table_registry_repo
    from src.source_access.read_guard import PassthroughProtection

    try:
        view = load_connection_view()
        rows = table_registry_repo().list_by_source("bigquery")
    except Exception:
        logger.exception(
            "bigquery enforcement modes: registry or connections unreadable; withholding the service attach "
            "(fail closed)"
        )
        return BigQueryReadPosture(service_attach=False, any_passthrough=True, protection=PassthroughProtection())
    passthrough_rows = []
    service_remote = False
    default_project = default_data_project()
    modes = registry_modes(rows, view, default_project)
    for row in rows:
        if modes.get(str(row.get("id"))) == "passthrough":
            passthrough_rows.append(row)
        elif (row.get("query_mode") or "") == "remote":
            service_remote = True
    return BigQueryReadPosture(
        service_attach=service_remote or not passthrough_rows,
        any_passthrough=bool(passthrough_rows),
        protection=PassthroughProtection.for_rows(
            passthrough_rows, withheld=_withheld_stored_rows(rows, passthrough_rows, default_project)
        ),
    )


def _withheld_stored_rows(
    rows: list[Mapping[str, Any]], passthrough_rows: list[Mapping[str, Any]], default_project: str | None
) -> list[Mapping[str, Any]]:
    if not passthrough_rows:
        return []
    from src.source_access.stored_results import StoredResultGate

    passthrough_ids = {str(r.get("id")) for r in passthrough_rows}
    gate = StoredResultGate(rows, resolver=_FixedModes(passthrough_ids), default_project=default_project)
    return [r for r in rows if str(r.get("id")) not in passthrough_ids and gate.materialized_input_withheld(r)]


class _FixedModes:
    def __init__(self, passthrough_ids: set[str]) -> None:
        self._passthrough = passthrough_ids

    def is_passthrough(self, row: Mapping[str, Any] | None) -> bool:
        return str((row or {}).get("id")) in self._passthrough


def registry_modes(
    rows: Iterable[Mapping[str, Any]], view: ConnectionView, default_project: str | None
) -> dict[str, str]:
    rows = [r for r in rows if is_bigquery_row(r)]
    shared = passthrough_physical_targets(rows, lambda r: mode_in_view(r, view), default_project)
    return {
        str(row.get("id")): (
            "passthrough"
            if mode_in_view(row, view) == "passthrough" or shares_passthrough_target(row, shared, default_project)
            else mode_in_view(row, view)
        )
        for row in rows
    }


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

    def audit_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self.mode_before != self.mode_after:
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
    modes = [(r, old_modes[str(r.get("id"))], new_modes[str(r.get("id"))]) for r in rows]
    flipped = [r for r, old, new in modes if old != "passthrough" and new == "passthrough"]
    if after_project.resolved:
        widened = [r for r, old, new in modes if old == "passthrough" and new != "passthrough"]
    else:
        widened = [r for r, old, _ in modes if old == "passthrough" and mode_in_view(r, after_view) != "passthrough"]
    _refuse_passthrough(flipped, setting_passthrough=setting_passthrough)
    _refuse_widening(widened, confirm_widen=confirm_widen)
    return widened


def _bigquery_rows() -> list[Mapping[str, Any]]:
    from src.repositories import table_registry_repo

    return [r for r in table_registry_repo().list_by_source("bigquery") if is_bigquery_row(r)]


def _gate_view_change(
    before: ConnectionView, after: ConnectionView, *, setting_passthrough: bool, confirm_widen: bool
) -> list[Mapping[str, Any]]:
    default_project = default_data_project()
    return _gate_modes(
        _bigquery_rows(),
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
    view = load_connection_view()
    if view.default is not None:
        return 0
    widened = _gate_modes(
        _bigquery_rows(),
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
    before = load_connection_view()
    after = _view_with(before, conn_row_after, make_default=make_default)
    previous = before.by_id.get(str(conn_row_after["id"]))
    mode_before = connection_enforcement_mode(previous) if previous is not None else None
    mode_after = connection_enforcement_mode(conn_row_after)
    setting_passthrough = mode_after == "passthrough" and mode_before != "passthrough"
    if setting_passthrough and not passthrough_backend_available():
        from src.repositories import RequiresPostgresBackend

        raise RequiresPostgresBackend("BigQuery passthrough enforcement")
    widened = _gate_view_change(before, after, setting_passthrough=setting_passthrough, confirm_widen=confirm_widen)
    return ConnectionModeChange(mode_before=mode_before, mode_after=mode_after, tables_widened=len(widened))


def gate_connection_delete(conn_row: Mapping[str, Any], *, confirm_widen: bool) -> ConnectionModeChange:
    before = load_connection_view()
    conn_id = str(conn_row["id"])
    after = ConnectionView(
        by_id={k: v for k, v in before.by_id.items() if k != conn_id},
        default=None if before.default is not None and str(before.default["id"]) == conn_id else before.default,
    )
    widened = _gate_view_change(before, after, setting_passthrough=False, confirm_widen=confirm_widen)
    return ConnectionModeChange(
        mode_before=connection_enforcement_mode(conn_row), mode_after=None, tables_widened=len(widened)
    )


@dataclass(frozen=True)
class TableModeChange:
    widened: tuple[str, ...] = ()

    def audit_params(self) -> dict[str, Any]:
        if not self.widened:
            return {}
        return {"tables_widened": len(self.widened), "widened_tables": list(self.widened)}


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
    from src.repositories import table_registry_repo

    table_id = str((after_row or before_row or {}).get("id"))
    view = load_connection_view()
    rows = [r for r in table_registry_repo().list_by_source("bigquery") if is_bigquery_row(r)]
    before_rows = _registry_with(rows, table_id, before_row)
    after_rows = _registry_with(rows, table_id, after_row)
    default_project = default_data_project()
    before = registry_modes(before_rows, view, default_project)
    after = registry_modes(after_rows, view, default_project)
    flipped = [
        r
        for r in after_rows
        if after[str(r.get("id"))] == "passthrough" and before.get(str(r.get("id"))) != "passthrough"
    ]
    _refuse_passthrough(flipped, setting_passthrough=bool(flipped))
    widened = [
        r for r in before_rows if before[str(r.get("id"))] == "passthrough" and after.get(str(r.get("id"))) == "service"
    ]
    _refuse_widening(widened, confirm_widen=confirm_widen)
    return TableModeChange(widened=tuple(sorted(str(r.get("id")) for r in widened)))


def refuse_local_copy(row: Mapping[str, Any]) -> None:
    if not is_bigquery_row(row) or (row.get("query_mode") or "") != "materialized":
        return
    if effective_enforcement_mode(row) != "passthrough":
        return
    from src.source_access.refusals import SourceAccessRefusal

    raise SourceAccessRefusal("local_copy_forbidden", connection="bigquery", status_code=409, hint=LOCAL_COPY_HINT)
