"""Catalog endpoints — table profiles, metrics."""

import json
import logging
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.table_docs import TableGotcha, normalize_gotchas, normalize_platforms
from app.auth.access import _allowed_ids_for_user, is_unrestricted_admin
from app.auth.dependencies import _get_db, get_current_user
from app.utils import get_data_dir as _get_data_dir
from connectors.internal.claude_enterprise_notes import (
    TOKEN_TABLES,
    claude_enterprise_notes,
    claude_enterprise_notes_for,
)
from src.registry_view_name import display_name_for_registry_row, view_name_for_registry_row
from src.rbac import can_access_table, get_accessible_ids, get_accessible_tables, switched_off_table
from src.table_retirement import catalog_retirement_fields, retired_refusal, retirement_of
from src.repositories import (
    data_packages_repo,
    profile_repo,
    sync_state_repo,
    table_registry_repo,
)
from src.sync_state_key import fetch_sync_state_row_for_registry_row
from src.table_profile_owner import profile_owner_ids_by_name

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


class CatalogRetirement(BaseModel):
    replaced_by: str | None = None
    note: str | None = None


class CatalogTableItem(BaseModel):
    id: str
    name: str
    display_name: str | None = Field(
        default=None,
        description="The name to show a person: for a table made from an uploaded file, the file's name; "
        "otherwise the table's name.",
    )
    query_name: str | None = Field(
        default=None, description="The name a query reads the table by, the one to write in SQL."
    )
    description: str | None = None
    source_type: str | None = None
    sync_strategy: str | None = None
    query_mode: str = "local"
    last_sync: str | None = None
    last_sync_status: str | None = None
    # TEAG-45 Part 1c — the per-table refresh behaviour (`on_change` /
    # `manual` / `scheduled` / `always`, from `src.scheduler.
    # classify_schedule`) and, for Keboola, the freshness stamps the
    # change-detection sidecar records. Mirrors `GET /api/admin/registry`'s
    # fields of the same name (`app.api.admin._read_registry`) so REST, the
    # CLI (`agnes catalog`) and MCP never disagree on what "fresh" means for
    # a table (command-UX sync-map). `None` for a non-Keboola row.
    refresh_mode: str | None = None
    downloaded_at: str | None = None
    upstream_changed_at: str | None = None
    retired: CatalogRetirement | None = None
    replaces: list[str] = []


class CatalogTablesResponse(BaseModel):
    tables: list[CatalogTableItem]
    count: int


class CatalogTableColumn(BaseModel):
    name: str | None = None
    type: str | None = None
    nullable: bool = True
    masked: bool = False


class CatalogRelatedTable(BaseModel):
    id: str
    name: str


class CatalogParentPackage(BaseModel):
    slug: str
    name: str


class CatalogTableRestriction(BaseModel):
    state: str
    reason: str
    hidden_columns: list[str] = []


class CatalogTableDetail(BaseModel):
    id: str
    name: str
    display_name: str | None = None
    description: str | None = None
    color: str | None = None
    icon: str | None = None
    query_mode: str = "local"
    source_type: str | None = None
    rows: int | None = None
    size_bytes: int | None = None
    last_sync: str | None = None
    columns: list[CatalogTableColumn]
    parent_packages: list[CatalogParentPackage]
    pairs_well_with: list[CatalogRelatedTable]
    sample_questions: list[str]
    things_to_know: str
    grain: str | None = None
    platforms: list[str] = []
    partition_col: str | None = None
    history: str | None = None
    gotchas: list[TableGotcha] = []
    restriction: CatalogTableRestriction | None = None


def _access_denied(table_name: str, user: dict, conn) -> HTTPException:
    return HTTPException(
        status_code=403, detail=retired_refusal(table_name, user, conn) or f"Access denied to table '{table_name}'"
    )


def _profile_restriction(table_name: str, user: dict, *, admin_bypass: bool = False) -> dict | None:
    """Table access policies (§11's "sharper leak"): a stored profile's
    min/max/sample_values/top_values are row CONTENT, computed from the
    physical table at sync/refresh time — independent of any policy
    attached to the row later. Neither ``get_table_profile`` nor
    ``refresh_profile`` filtered any of that before this task, so a
    policied table's per-column stats were fully visible to any caller who
    merely passed the table-level ``can_access_table`` check, the exact gap
    a policy exists to close.

    Returns the replacement payload when the stats must be withheld, or
    ``None`` when the caller should see the profile unchanged — no policy
    on this table (including a table absent from the registry entirely,
    e.g. the legacy ``profiles.json`` fallback below), OR an admin (§12's
    bypass, decided the same way ``policied_relation`` decides it
    everywhere else).

    Deliberately checked in two steps rather than one ``policied_relation``
    call: ``policied_relation`` raises ``PolicyError`` for "table not
    registered" and gives no way to tell that apart from "registered, but
    some other resolution problem" — and the former is the routine case for
    a name that only exists in ``profiles.json``, which must NOT be treated
    as restricted (this feature applies to registered tables only). Once a
    row with ``access_policy_sql`` is confirmed to exist, ``policied_relation``
    resolves it and any FURTHER failure (unresolvable identity, a live
    policy-execution problem) fails closed here exactly like every other
    policy surface (§17): withhold the stats rather than guess.
    """
    from src.repositories import table_registry_repo

    row = table_registry_repo().get(table_name) or table_registry_repo().get_by_name(table_name)
    if not row or not row.get("access_policy_sql"):
        return None

    if admin_bypass:
        from src.access_policy import PolicyError, PolicyIdentityUnresolvable, policied_relation

        try:
            relation = policied_relation(row["id"], user)
        except (PolicyIdentityUnresolvable, PolicyError):
            relation = None

        if relation is not None and not relation.policied:
            return None

    return {
        "table_id": row["id"],
        "policy_restricted": True,
        "message": (
            "this table has an access policy attached; per-column profile statistics "
            "(min/max/sample values/top values) are withheld for every caller"
        ),
    }


def _refuse_materialized_bigquery_profile(table_name: str, user: dict) -> None:
    from src.source_access.refusals import refuse_materialized_bigquery

    repo = table_registry_repo()
    refuse_materialized_bigquery(user, repo.get(table_name) or repo.get_by_name(table_name))


@router.get("/profile/{table_name:path}")
def get_table_profile(
    table_name: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Get profiler data for a specific table."""
    owner = table_registry_repo().get(table_name)
    owner_id = owner["id"] if owner else profile_owner_ids_by_name().get(table_name)
    subject = owner_id or table_name
    if not can_access_table(user, subject, conn):
        raise _access_denied(subject, user, conn)
    _refuse_materialized_bigquery_profile(subject, user)
    profile = profile_repo().get(owner_id) if owner_id else None
    if not profile or not owner_id:
        # Fallback: try loading from profiles.json on disk
        profiles_path = _get_data_dir() / "src_data" / "metadata" / "profiles.json"
        if profiles_path.exists():
            try:
                all_profiles = json.loads(profiles_path.read_text())
                tables = all_profiles.get("tables", all_profiles)
                if table_name in tables:
                    return _profile_restriction(table_name, user) or tables[table_name]
            except Exception:
                pass
        raise HTTPException(status_code=404, detail=f"Profile not found for '{table_name}'")
    return _profile_restriction(owner_id, user) or profile


@router.get("/tables", response_model=CatalogTablesResponse)
def list_catalog_tables(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """List all available tables from table_registry."""
    repo = table_registry_repo()
    all_tables = repo.list_all()

    # Resolve the accessible-table set ONCE per request (was: one
    # ``can_access_table`` call per row — an N+1 that serialized ~8-9
    # round-trips per table over ~115 tables). ``None`` means admin/all.
    _accessible_ids = get_accessible_tables(user, conn)
    _allowed = None if _accessible_ids is None else set(_accessible_ids)
    retirement_fields = catalog_retirement_fields()
    all_tables = [
        t for t in all_tables if (_allowed is None or t["id"] in _allowed) and not switched_off_table(t["id"])
    ]

    # Sync-freshness fields (#2535, ``agnes watch`` polling). Same batched
    # read as ``app.api.admin._read_registry`` — one ``get_all_states()``
    # call, never one ``get_table_state`` per row — and the same defensive
    # try/except: if sync_state is unreadable, the catalog still serves the
    # base fields rather than 500ing on a polling client.
    from src.sync_state_key import sync_state_row_for_registry_row

    state_by_key: dict[str, dict[str, Any]] = {}
    try:
        for row in sync_state_repo().get_all_states():
            tid = row.get("table_id")
            if tid:
                state_by_key[tid] = row
    except Exception:
        logger.exception("Failed to read sync_state for catalog tables")

    # TEAG-45 Part 1c: same per-table refresh-mode + Keboola freshness
    # signals as `GET /api/admin/registry`, read once for the whole catalog
    # rather than once per row — see `app.api.admin._keboola_change_
    # detection_status` for the sidecar/extract shapes it tolerates.
    from app.api.admin import _keboola_change_detection_status, keboola_freshness_fields
    from src.scheduler import refresh_mode_for_row

    kb_sidecar: dict[str, dict[str, Any]] = {}
    kb_downloaded_at: dict[str, Any] = {}
    try:
        kb_sidecar, kb_downloaded_at = _keboola_change_detection_status()
    except Exception:
        logger.exception("Failed to read Keboola freshness signals for catalog tables")

    ce_notes = claude_enterprise_notes(all_tables, lambda _table_id: True)
    tables = []
    for t in all_tables:
        # #2606: same id-then-name join as `_read_registry`, through the
        # shared resolver so a hit the row's own `key_kind` contradicts is
        # refused — an orphan keyed by the NAME of an unregistered table is
        # no longer reported as this table's sync status.
        state = sync_state_row_for_registry_row(t, state_by_key)
        ls = state.get("last_sync") if state else None
        fresh = keboola_freshness_fields(t, state, kb_sidecar, kb_downloaded_at)
        tables.append(
            {
                "id": t["id"],
                "name": t["name"],
                "display_name": display_name_for_registry_row(t),
                "query_name": view_name_for_registry_row(t),
                "description": ce_notes.description(t["id"], t.get("description")),
                "source_type": t.get("source_type"),
                "sync_strategy": t.get("sync_strategy"),
                "query_mode": t.get("query_mode", "local"),
                "last_sync": ls.isoformat() if hasattr(ls, "isoformat") else ls,
                "last_sync_status": (state.get("status") if state else None) or "pending",
                "refresh_mode": refresh_mode_for_row(t),
                "downloaded_at": fresh["downloaded_at"],
                "upstream_changed_at": fresh["upstream_changed_at"],
                **retirement_fields(t["id"]),
            }
        )
    return {"tables": tables, "count": len(tables)}


def table_parent_packages_and_access(
    table_id: str, user: dict, conn: duckdb.DuckDBPyConnection
) -> tuple[list[dict[str, str]], bool]:
    from app.resource_types import ResourceType

    pkg_repo = data_packages_repo()
    is_admin = is_unrestricted_admin(user, conn)
    accessible_pkg_ids = get_accessible_ids(user, ResourceType.DATA_PACKAGE.value, conn)
    if accessible_pkg_ids is None:
        accessible_pkg_ids = _allowed_ids_for_user(user["id"], ResourceType.DATA_PACKAGE.value, conn)
    parent_packages: list[dict[str, str]] = []
    has_grant = False
    try:
        member_map = pkg_repo.list_member_ids_bulk()
        for p in pkg_repo.list(limit=10000):
            mem_ids = member_map.get(p["id"], [])
            if table_id not in mem_ids:
                continue
            parent_packages.append({"slug": p["slug"], "name": p["name"]})
            if not has_grant and not is_admin:
                if p["id"] in accessible_pkg_ids:
                    has_grant = True
    except Exception:
        logger.warning("could not enumerate parent packages for %s", table_id, exc_info=True)
    allowed = is_admin or (has_grant and retirement_of(table_id) is None) or can_access_table(user, table_id, conn)
    return parent_packages, allowed


def table_not_shared_detail(table_id: str, user: dict, conn) -> str:
    return retired_refusal(table_id, user, conn) or f"not_shared:table:{table_id}"


@router.get("/tables/{table_id}", response_model=CatalogTableDetail)
def get_catalog_table_detail(
    table_id: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Return one catalog table's detail: columns, sync state, related tables and parent packages."""
    from app.web.catalog_view import table_columns

    table_repo = table_registry_repo()
    table = table_repo.get(table_id)
    if not table:
        raise HTTPException(status_code=404, detail="table_not_found")

    if table.get("bucket") and table.get("source_table"):
        from connectors.keboola.storage_api import normalize_source_table

        table = {**table, "source_table": normalize_source_table(table["bucket"], table["source_table"])}

    parent_packages, allowed = table_parent_packages_and_access(table_id, user, conn)
    if not allowed:
        raise HTTPException(status_code=403, detail=table_not_shared_detail(table_id, user, conn))

    pairs: list[dict[str, str]] = []
    for related_id in table.get("pairs_well_with") or []:
        related = table_repo.get(related_id)
        if related:
            pairs.append({"id": related["id"], "name": related["name"]})

    columns = table_columns(conn, user, table_id, table)
    last_sync_state = fetch_sync_state_row_for_registry_row(table, sync_state_repo().get_table_state) or {}
    last_sync = last_sync_state.get("last_sync")
    is_remote = (table.get("query_mode") or "local") == "remote"
    size_bytes = (
        None
        if is_remote
        else (last_sync_state.get("file_size_bytes") or last_sync_state.get("uncompressed_size_bytes"))
    )

    from app.services.restricted_tables import NO_ACCESS, table_restriction

    restriction = table_restriction(table_id, user)
    no_access = restriction is not None and restriction["state"] == NO_ACCESS
    if no_access:
        size_bytes = None

    return {
        "id": table["id"],
        "name": table["name"],
        "display_name": display_name_for_registry_row(table),
        "description": claude_enterprise_notes_for(user, conn).description(table_id, table.get("description"))
        if table_id in TOKEN_TABLES
        else table.get("description"),
        "color": table.get("color"),
        "icon": table.get("icon"),
        "query_mode": table.get("query_mode") or "local",
        "source_type": table.get("source_type"),
        "rows": None if is_remote or no_access else last_sync_state.get("rows"),
        "size_bytes": size_bytes,
        "last_sync": last_sync.isoformat() if hasattr(last_sync, "isoformat") else last_sync,
        "columns": columns,
        "parent_packages": parent_packages,
        "pairs_well_with": pairs,
        "sample_questions": table.get("sample_questions") or [],
        "things_to_know": table.get("things_to_know") or "",
        "grain": table.get("grain"),
        "platforms": normalize_platforms(table.get("platforms")),
        "partition_col": table.get("partition_col"),
        "history": table.get("history"),
        "gotchas": normalize_gotchas(table.get("gotchas")),
        "restriction": restriction,
    }


@router.get("/metrics/{metric_path:path}", deprecated=True)
def get_metric(
    metric_path: str,
    user: dict = Depends(get_current_user),
):
    """Deprecated: use GET /api/metrics/{metric_id} instead."""
    from fastapi.responses import RedirectResponse

    metric_id = metric_path.replace(".yml", "")
    return RedirectResponse(url=f"/api/metrics/{metric_id}", status_code=301)


@router.post("/profile/{table_name}/refresh")
def refresh_profile(
    table_name: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Re-generate profile for a table on demand."""
    owner_id = profile_owner_ids_by_name().get(table_name)
    subject = owner_id or table_name
    if not can_access_table(user, subject, conn):
        raise _access_denied(subject, user, conn)
    _refuse_materialized_bigquery_profile(subject, user)
    from app.utils import resolve_local_layout_target
    from src.profiler import TableInfo, profile_table

    # The single-file lookup goes through `resolve_local_parquet` rather than a
    # fourth hand-rolled `rglob(f"data/{name}.parquet")`. The name arrives on
    # the request path and was pasted straight into that pattern, so it was not
    # naming a table so much as searching for one: `*` matched whichever parquet
    # came first and stored ITS statistics under the requested name, and none of
    # the segment validation or realpath containment the resolvers gained
    # applied here (Devin Review on #1198). This endpoint resolves a target
    # before the registry is consulted, so it cannot lean on a row existing.
    #
    # A partitioned table is a DIRECTORY of per-period parquets, so the
    # single-file lookup finds nothing for one that is perfectly synced.
    # `profile_table` takes the directory as-is (it builds a recursive `**`
    # read expression from it), which is exactly what the scheduled profiling
    # run already passes — only this manual refresh could not reach it.
    #
    # `resolve_local_layout_target` rather than
    # `resolve_local_parquet(...) or resolve_local_partition_dir(...)`: that
    # hand-written expression was a third copy of the layout precedence (flat
    # always wins), so a table holding BOTH layouts (#1339) got profiled from
    # whichever one the read surfaces were not serving. The helper applies the
    # shared freshness comparator and, absent a collision, resolves exactly as
    # the expression did — including across sources.
    target = resolve_local_layout_target(table_name)
    if target is None:
        raise HTTPException(status_code=404, detail=f"No parquet for '{table_name}'")
    if owner_id is None:
        raise HTTPException(status_code=404, detail=f"No single registered table is named '{table_name}'")

    try:
        table_info = TableInfo(name=table_name, table_id=owner_id)
        profile = profile_table(table_info, target, [], {}, {})
        # Recompute + persist unconditionally — the STORED profile must stay
        # fresh for the admin/no-policy case (app/api/sync.py's own scheduled
        # run does the same, unfiltered, for the same reason). Only the
        # RESPONSE to THIS caller is gated.
        profile_repo().save(owner_id, profile)
        from app.api.v2_catalog import invalidate_for_table

        invalidate_for_table(owner_id)
        restricted = _profile_restriction(owner_id, user, admin_bypass=True)
        if restricted is not None:
            return {"status": "ok", **restricted}
        return {"status": "ok", "table": table_name, "columns": len(profile.get("columns", {}))}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Profile failed: {e}") from e
