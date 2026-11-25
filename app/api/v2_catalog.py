"""GET /api/v2/catalog — list tables visible to caller (spec §3.1).

History note
------------
0.47.0 enriched remote rows with BigQuery metadata (rows / size_bytes /
partition_by / clustered_by) by fetching from BQ *inside the request*
through a per-table TTL cache. On a cold cache that fanned out to O(N)
sequential BQ jobs API roundtrips and reliably exceeded the CLI's 30 s
``httpx.ReadTimeout`` against partitioned tables. This module now reads
those fields exclusively from the persistent ``bq_metadata_cache`` table
(populated by ``app/api/bq_metadata_refresh.py`` on a scheduler tick).
The request path never calls BQ.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, Request, Response
from fastapi.encoders import jsonable_encoder

from app.api.v2_cache import TTLCache
from app.auth.dependencies import _get_db, get_current_user
from app.utils import LocalParquetIndex
from src.audit_helpers import client_kind_from_user, identity_for_audit
from src.rbac import get_accessible_tables, switched_off_table
from src.registry_view_name import display_name_for_registry_row
from src.repositories import (
    audit_repo,
    bq_metadata_cache_repo,
    sync_state_repo,
    table_registry_repo,
)
from src.request_memo import request_memo_scope
from src.table_retirement import catalog_retirement_fields

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v2", tags=["v2"])

# Global cache of the raw table_registry rows. RBAC is enforced PER REQUEST
# against this list, mirroring v2_schema.py / v2_sample.py — caching the
# RBAC-filtered payload per user used to leave revoked users seeing tables
# for up to TTL after a permission flip. Cache is single-keyed; the TTL
# matches the documented `api.catalog_cache_ttl_seconds` default at
# `config/instance.yaml.example`. The config knob isn't wired through yet
# (same status as schema/sample caches), so changing it in instance.yaml is
# a no-op — tracked separately.
_table_rows_cache = TTLCache(maxsize=1, ttl_seconds=300)
_TABLE_ROWS_KEY = "all"

_SERVER_SIDE_HINT = "server-side only — query via `agnes query` (auto-routes to the server)"
_SERVER_SIDE_HINT_TOOLS = "server-side only — run it with the `query` tool (auto-routes to the server)"


def _flavor_for(source_type: str, query_mode: str = "") -> str:
    """Which SQL dialect a caller should write for this row.

    Follows the execution engine, not the source: a materialized Databricks
    row is a local parquet queried by DuckDB, so it is `duckdb` — only a
    `query_mode='remote'` row's statement actually reaches the warehouse. The
    schema endpoint applies the same rule (`app/api/v2_schema.py`); the two
    must agree or an agent is told one dialect and validated against another.
    """
    if source_type == "bigquery":
        return "bigquery"
    if source_type == "databricks" and query_mode == "remote":
        return "databricks"
    return "duckdb"


# Generic ``where_examples`` templates the catalog surfaces as a starting
# point for AI consumers. Each entry is a tuple of ``(predicate_text,
# required_columns)``: the template is only included in the response when
# every required column is present in the table's actual schema (from
# ``bq_metadata_cache.known_columns``). This prevents the old behavior of
# always advertising ``country_code = 'CZ'`` on tables that have no
# ``country_code`` column at all.
_BQ_WHERE_TEMPLATES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("event_date > DATE '2026-01-01'", ("event_date",)),
    ("country_code = 'CZ' AND platform = 'web'", ("country_code", "platform")),
)


def _examples_for(source_type: str, known_columns: list[str] | None) -> list[str]:
    """Return generic ``where_examples`` filtered against the table's
    actual columns. ``known_columns`` comes from the persistent metadata
    cache; when it is unknown (None) or empty, return an empty list
    instead of a possibly-wrong template — silence is better than
    misleading hints for AI consumers."""
    if source_type != "bigquery":
        return []
    if not known_columns:
        return []
    cols = set(known_columns)
    return [predicate for predicate, required in _BQ_WHERE_TEMPLATES if all(c in cols for c in required)]


def _fetch_hint(
    table_id: str,
    source_type: str,
    server_only: bool = False,
    query_mode: str = "",
    surface: str = "cli",
    distributed: bool = True,
) -> str:
    if surface == "mcp":
        return _fetch_hint_tools(table_id, source_type, server_only, query_mode, distributed)
    if server_only:
        # Materialized/local on the server but NOT synced to the analyst laptop
        # (`agnes pull` skips server_only rows), so it has no local view — the
        # only way to query it is server-side via --remote. Takes precedence
        # over source_type: a bigquery-materialized table can also be
        # server_only, and the snapshot-create hint would be wrong there too.
        return "server-only — not synced locally; query via `agnes query --remote`"
    if source_type == "bigquery":
        return f"agnes snapshot create {table_id} --select <cols> --where '<BQ predicate>' --limit <N>"
    if query_mode == "remote":
        # A remote row on any other engine has no parquet and no local view,
        # so "already local" below would send the caller straight into a
        # failing local query — the same misroute #898 fixed for internal
        # tables. Snapshot-create is BigQuery-only, hence the separate hint.
        return "remote — no local copy; query via `agnes query --remote`"
    if not distributed:
        return _SERVER_SIDE_HINT
    if source_type == "internal":
        # Internal tables live in the server state backend and are never
        # distributed to analyst laptops: `agnes pull` skips them and the
        # sync API refuses to sign parquet URLs for them, so there is NO
        # local view — "already local" would misroute a client straight
        # into a failing local query (#898). `agnes query` auto-routes
        # server-side.
        return _SERVER_SIDE_HINT
    return "already local — query directly via `agnes query`"


def _fetch_hint_tools(
    table_id: str, source_type: str, server_only: bool, query_mode: str, distributed: bool = True
) -> str:
    if server_only:
        return "server-only — not synced locally; run it with the `query` tool (scope auto or server)"
    if source_type == "bigquery":
        return f"snapshot_create(table_id='{table_id}', select=[<cols>], where='<BQ predicate>', limit=<N>)"
    if query_mode == "remote":
        return "remote — no local copy; run it with the `query` tool (scope server)"
    if source_type == "internal" or not distributed:
        return _SERVER_SIDE_HINT_TOOLS
    return "already local — query directly with the `query` tool"


# Coarse size buckets for `rough_size_hint`. Boundaries chosen so an analyst
# Claude can decide tool by inspection: anything `large` or worse implies
# `agnes snapshot create` over `agnes query --remote`. Numbers reflect the
# default `bq_max_scan_bytes` 5 GiB ceiling — at "large" you're already at
# half the per-query gate and a naive `--remote` is likely to refuse.
_SIZE_BUCKETS = (
    (10 * 2**20, "small"),  # ≤10 MiB
    (100 * 2**20, "small"),  # ≤100 MiB still small (analyst-laptop scale)
    (1 * 2**30, "medium"),  # ≤1 GiB
    (10 * 2**30, "large"),  # ≤10 GiB
)


def _stack_package_table_ids(user: Any, conn: duckdb.DuckDBPyConnection) -> frozenset[str]:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType
    from app.services.stack_resolver import StackResolver
    from src.repositories import data_packages_repo

    subject = user if isinstance(user, PRINCIPAL_TYPES) else user["id"]
    try:
        entries = StackResolver(conn).stack(subject, ResourceType.DATA_PACKAGE)
        pulled = {e.id for e in entries if e.materialized}
        if not pulled:
            return frozenset()
        return frozenset(data_packages_repo().list_member_table_ids(pulled))
    except Exception:
        logger.exception("Failed to resolve stack data packages for v2 catalog")
        return frozenset()


def _bucket_size(byte_count: int) -> str:
    for cap, label in _SIZE_BUCKETS:
        if byte_count <= cap:
            return label
    return "very_large"


def _materialized_parquet_size_bucket(
    table_id: str,
    source_type: str,
    query_mode: str,
    *,
    registry_name: str | None = None,
    parquet_index: LocalParquetIndex | None = None,
) -> str | None:
    """Size hint for rows whose data is on the server filesystem
    (``local`` or ``materialized``). Cheap ``Path.stat()``; never blocks.

    Resolves the parquet by source-name-agnostic lookup: the extract directory
    is not necessarily the ``source_type`` (e.g. the bundled `demo` extract
    registers tables as 'local' but lives under ``extracts/demo/``), so keying
    the path off ``source_type`` silently lost the size hint for such rows.

    A PARTITIONED table is a directory of per-period parquets, so there is no
    single file to ``stat()`` — its size is the sum over the parts
    (``local_parquet_size_bytes``), which is what the extractor and the sync
    state already record for it. Before that it had no hint at all, and an
    analyst-facing agent reading the catalog saw a fully-synced table as
    sizeless (Devin Review on #1189).

    ``registry_name`` is the row's ``name`` — the key the sync actually files
    the parquet under. Without it the hint was null for every row whose id was
    slugified from a differing name, while ``/schema``, ``/scan`` and
    ``/sample`` resolved those rows fine (Devin Review on #1516).
    """
    if not source_type:
        return None
    try:
        from app.utils import local_parquet_size_bytes

        size = local_parquet_size_bytes(table_id, source_type, registry_name=registry_name, parquet_index=parquet_index)
        if size is None:
            return None
        return _bucket_size(size)
    except Exception:
        # Filesystem stat() race / permissions / weird DATA_DIR — fall back
        # to null rather than crash the whole catalog response.
        return None


def _hint_for_row(
    row: dict[str, Any],
    bq_cache_index: dict[str, dict[str, Any]],
    parquet_index: LocalParquetIndex | None = None,
) -> dict[str, Any]:
    """Resolve the per-row metadata bundle the catalog response surfaces.

    Branches:
      - ``local`` / ``materialized`` → on-disk parquet ``stat()`` (cheap).
      - ``remote`` (BigQuery) → pre-computed row from ``bq_metadata_cache``,
        populated by the scheduler-driven refresh. Never touches BQ here.

    Always returns ``metadata_freshness`` (``fresh`` / ``stale`` /
    ``never_fetched`` / ``error`` / ``not_applicable``) so AI consumers can
    decide whether to trust ``rows`` / ``size_bytes`` or treat them as
    advisory.
    """
    table_id = row["id"]
    source_type = row.get("source_type") or ""
    query_mode = row.get("query_mode") or "local"

    if query_mode in ("local", "materialized"):
        return {
            "rough_size_hint": _materialized_parquet_size_bucket(
                table_id,
                source_type,
                query_mode,
                registry_name=row.get("name"),
                parquet_index=parquet_index,
            ),
            "entity_type": None,
            "known_columns": [],
            "metadata_freshness": "not_applicable",
        }

    if query_mode != "remote":
        return {
            "rough_size_hint": None,
            "entity_type": None,
            "known_columns": [],
            "metadata_freshness": "not_applicable",
        }

    # A remote row on an engine with no metadata cache. `never_fetched` would
    # imply a refresh is pending; nothing is scheduled to fetch this, so say so
    # — the BQ metadata cache is BigQuery's, and Databricks exposes no
    # equivalent size/partition metadata through the Statement Execution API.
    if source_type != "bigquery":
        return {
            "rough_size_hint": None,
            "entity_type": None,
            "known_columns": [],
            "metadata_freshness": "not_applicable",
        }

    # Remote: read from the persistent cache; never call BQ here.
    from app.api.bq_metadata_refresh import compute_freshness

    cache_row = bq_cache_index.get(table_id)
    freshness = compute_freshness(cache_row)

    if cache_row is None:
        return {
            "rough_size_hint": None,
            "rows": None,
            "size_bytes": None,
            "partition_by": None,
            "clustered_by": [],
            "entity_type": None,
            "known_columns": [],
            "metadata_freshness": freshness,
        }

    size_bytes = cache_row.get("size_bytes")
    return {
        "rough_size_hint": _bucket_size(size_bytes) if size_bytes is not None else None,
        "rows": cache_row.get("rows"),
        "size_bytes": size_bytes,
        "partition_by": cache_row.get("partition_by"),
        "clustered_by": cache_row.get("clustered_by") or [],
        "entity_type": cache_row.get("entity_type"),
        "known_columns": cache_row.get("known_columns") or [],
        "metadata_freshness": freshness,
    }


#: Coordination-backend pub/sub channel carrying cache-invalidation events
#: across api-serving replicas. Payload is ``json.dumps({"scope": "table"|
#: "all", "table": <id or None>})``. Subscribed in ``app.main``'s lifespan
#: (every api-serving process); see ``_on_cache_invalidate`` there.
CACHE_INVALIDATE_CHANNEL = "cache-invalidate"


def _publish_cache_invalidate(*, scope: str, table: str | None) -> None:
    """Broadcast an invalidation on :data:`CACHE_INVALIDATE_CHANNEL` so every
    OTHER api-serving replica drops the same local caches.

    Best-effort: a coordination-backend hiccup must never fail an admin
    registry mutation whose local caches (this process's) are already
    cleared — the other replicas simply keep serving their existing TTL a
    little longer, same as today's single-process behavior when there is
    only one replica. Memory backend: publish() only reaches subscribers in
    THIS process, so this is a harmless no-op fan-out when running as a
    single all-in-one instance (no other replica to reach).
    """
    import json

    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        coordination().publish(CACHE_INVALIDATE_CHANNEL, json.dumps({"scope": scope, "table": table}))
    except CoordinationUnavailable:
        logger.warning("cache-invalidate publish failed (coordination backend unavailable)")


def invalidate_for_table(table_id: str, *, _publish: bool = True) -> None:
    """Drop every per-table cache so the next /api/v2/* request reflects
    the just-registered / updated / unregistered row immediately. Owned
    by the catalog module so admin.py doesn't need to know which caches
    exist.

    The persistent ``bq_metadata_cache`` row is NOT invalidated here —
    the scheduler-driven refresh owns that lifecycle. Admins who need
    an immediate refresh after a registry edit should hit
    ``POST /api/v2/metadata-cache/refresh?table=<id>``.

    ``_publish`` (default ``True``): also broadcast this invalidation via
    the coordination backend so every other api-serving replica's local
    caches are dropped too. The lifespan subscriber in ``app.main`` calls
    this function with ``_publish=False`` when reacting to an INCOMING
    event from another replica — that keeps the local-drop path in one
    place ("route into the same invalidate functions") without ever
    re-publishing what it just received, so there is no echo loop back
    onto the channel.
    """
    from app.api import v2_sample, v2_schema
    from src import table_retirement

    _table_rows_cache.clear()
    table_retirement.invalidate()
    v2_schema._schema_cache.invalidate(table_id)
    # A POLICIED table's schema is cached per caller identity (user id,
    # email and live groups), under
    # `f"{table_id}|policy:{policy_cache_identity(...)!r}"` (table access
    # policies §9) — keys the exact-key `invalidate` above can never match.
    # Without this the caller kept the PRE-edit column list for the full
    # hour of `_schema_cache`'s TTL after an admin hid a column, and
    # `/api/v2/scan`'s where/select validator (same payload, via
    # `_resolve_schema`) went on treating the hidden column as
    # referenceable. The delimiter is part of the prefix so a table named
    # `orders` doesn't evict `orders_archive`'s entries.
    v2_schema._schema_cache.invalidate_prefix(f"{table_id}|")
    # Sample cache key is `f"{table_id}|{n}"`; clearing the whole sample
    # cache is heavier than precise invalidation, but registry-change
    # frequency (handful per day on a typical instance) doesn't justify
    # adding a prefix-invalidation primitive to TTLCache.
    v2_sample._sample_cache.clear()
    if _publish:
        _publish_cache_invalidate(scope="table", table=table_id)


def invalidate_all(*, _publish: bool = True) -> None:
    """Registry-wide analogue of ``invalidate_for_table`` — drop every per-table
    catalog cache (rows, schema, sample). For operations that rebuild many tables
    at once (e.g. ``POST /api/admin/registry/rebuild``), where clearing one schema
    entry at a time would miss tables and a catalog read taken before the rebuild
    could otherwise serve a stale (no-view) schema until TTL expiry. As with
    ``invalidate_for_table``, the persistent ``bq_metadata_cache`` is left to the
    scheduler-driven refresh.

    ``_publish`` — see :func:`invalidate_for_table`; identical echo-loop guard.
    """
    from app.api import v2_sample, v2_schema
    from src import table_retirement

    _table_rows_cache.clear()
    table_retirement.invalidate()
    v2_schema._schema_cache.clear()
    v2_sample._sample_cache.clear()
    if _publish:
        _publish_cache_invalidate(scope="all", table=None)


def build_catalog(conn: duckdb.DuckDBPyConnection, user: dict, surface: str = "cli") -> dict:
    rows = _table_rows_cache.get(_TABLE_ROWS_KEY)
    if rows is None:
        repo = table_registry_repo()
        rows = repo.list_all()
        _table_rows_cache.set(_TABLE_ROWS_KEY, rows)

    # TEAG-45 Part 1c — `refresh_mode` (generic) + Keboola freshness stamps
    # (`downloaded_at` / `upstream_changed_at`), the same fields
    # `GET /api/admin/registry` and `GET /api/catalog/tables` carry, so
    # `agnes catalog` and the MCP catalog tool never disagree with the
    # admin dashboard on what "fresh" means for a table (command-UX
    # sync-map). Read fresh per request, like the admin endpoint — cheap
    # (one JSON file + one DuckDB `_meta` read) and freshness data is
    # exactly what must not sit behind this module's 300s registry-row
    # cache.
    from app.api.admin import _keboola_change_detection_status, keboola_freshness_fields
    from src.scheduler import refresh_mode_for_row
    from src.sync_state_key import sync_state_row_for_registry_row

    kb_sidecar: dict[str, dict[str, Any]] = {}
    kb_downloaded_at: dict[str, Any] = {}
    try:
        kb_sidecar, kb_downloaded_at = _keboola_change_detection_status()
    except Exception:
        logger.exception("Failed to read Keboola freshness signals for v2 catalog")
    # A materialized Keboola row's `downloaded_at` is its `sync_state.last_sync`
    # (no `_meta` row exists for it) — one batched read, the same one
    # `GET /api/catalog/tables` and the admin registry make, never a per-row
    # lookup. Unreadable sync state only blanks that field.
    state_by_key: dict[str, dict[str, Any]] = {}
    try:
        for srow in sync_state_repo().get_all_states():
            tid = srow.get("table_id")
            if tid:
                state_by_key[tid] = srow
    except Exception:
        logger.exception("Failed to read sync_state for v2 catalog")

    # One DB read for all remote-row metadata. Indexed by table_id so the
    # per-row loop below stays O(N).
    bq_cache_index: dict[str, dict[str, Any]] = {r["table_id"]: r for r in bq_metadata_cache_repo().list_all()}

    # RBAC is enforced fresh per request. Revoking a user's access to a
    # table takes effect on their next call to this endpoint, not after the
    # cache TTL expires.
    #
    # Resolve the accessible set ONCE for the whole request instead of
    # calling can_access_table() per row (was ~8-9 serialized Postgres
    # round-trips x ~115 rows = 600+ round-trips / request). `None` means
    # admin/all; otherwise membership is a plain set lookup.
    _accessible_ids = get_accessible_tables(user, conn)
    allowed = None if _accessible_ids is None else set(_accessible_ids)
    retirement_fields = catalog_retirement_fields()

    stack_package_tables = (
        _stack_package_table_ids(user, conn) if any(r.get("source_type") == "collection" for r in rows) else frozenset()
    )

    parquet_index = LocalParquetIndex()
    visible = []
    for r in rows:
        if not (allowed is None or r["id"] in allowed) or switched_off_table(r["id"]):
            continue
        hint = _hint_for_row(r, bq_cache_index, parquet_index)
        # Table access policies (§11): `where_examples` / `partition_by` /
        # `clustered_by` are column-NAME-shaped hints sourced from
        # `hint["known_columns"]` — the UNFILTERED `bq_metadata_cache`, a
        # scheduler read of the physical table, independent of any policy
        # attached later. An EXCLUDE'd column could still surface here (a
        # WHERE-clause suggestion, a partitioning hint) even though Task 9's
        # effective_schema already hides it on every other schema surface.
        #
        # `allowed is None` mirrors `policied_relation`'s own admin-bypass
        # check — `get_accessible_tables` applies the SAME
        # `is_user_admin(...) and _credential_surface(...) == "all"` test
        # (src/rbac.py) — so this reuses data already computed above rather
        # than a second `policied_relation` resolve per row. Deliberately
        # SUPPRESSION, not full effective-schema derivation: this module's
        # own docstring states its design goal as never calling BQ / staying
        # cheap per request for the whole (~100+ row) listing, and a live
        # `policied_relation` + `effective_schema` DESCRIBE per
        # policied-remote row would break that. Row count / size_bytes /
        # entity_type stay unfiltered — same §10.1 aggregate-metadata
        # precedent as the row-count badge (an unfiltered COUNT is
        # accepted; column-shaped CONTENT is not).
        policy_restricted = bool(r.get("access_policy_sql")) and allowed is not None
        fresh = keboola_freshness_fields(
            r, sync_state_row_for_registry_row(r, state_by_key), kb_sidecar, kb_downloaded_at
        )
        source_type = r.get("source_type") or ""
        distributed = source_type != "collection" or r["id"] in stack_package_tables
        visible.append(
            {
                "id": r["id"],
                "name": r.get("name") or r["id"],
                "display_name": display_name_for_registry_row(r),
                "description": r.get("description") or "",
                "source_type": source_type,
                "query_mode": r.get("query_mode") or "local",
                # Distribution flag, decoupled from query_mode (#607): a
                # server_only row is materialized/local on the server but excluded
                # from `agnes pull`, so it must be queried via --remote. Surfaced
                # as structured metadata so tooling doesn't have to parse the
                # free-text description.
                "server_only": bool(r.get("server_only")) or not distributed,
                "sql_flavor": _flavor_for(source_type, r.get("query_mode") or ""),
                "where_examples": ([] if policy_restricted else _examples_for(source_type, hint.get("known_columns"))),
                "fetch_via": _fetch_hint(
                    r["id"],
                    source_type,
                    bool(r.get("server_only")),
                    r.get("query_mode") or "",
                    surface,
                    distributed,
                ),
                "rough_size_hint": hint.get("rough_size_hint"),
                "rows": hint.get("rows"),
                "size_bytes": hint.get("size_bytes"),
                "partition_by": None if policy_restricted else hint.get("partition_by"),
                "clustered_by": [] if policy_restricted else (hint.get("clustered_by") or []),
                "entity_type": hint.get("entity_type"),
                "metadata_freshness": hint.get("metadata_freshness"),
                "refresh_mode": refresh_mode_for_row(r),
                "downloaded_at": fresh["downloaded_at"],
                "upstream_changed_at": fresh["upstream_changed_at"],
                **retirement_fields(r["id"]),
            }
        )

    return {
        "tables": visible,
        "server_time": datetime.now(UTC).isoformat(),
    }


def _json_fragment(value: Any) -> bytes:
    try:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except TypeError:
        text = json.dumps(jsonable_encoder(value), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return text.encode("utf-8")


def encode_catalog(result: dict) -> bytes:
    members = []
    for key, value in result.items():
        if key == "tables":
            encoded = b"[" + b",".join(_json_fragment(table) for table in value) + b"]"
        else:
            encoded = _json_fragment(value)
        members.append(json.dumps(key, ensure_ascii=False).encode("utf-8") + b":" + encoded)
    return b"{" + b",".join(members) + b"}"


@router.get("/catalog", dependencies=[Depends(request_memo_scope)])
def catalog(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    # Plain ``def`` so FastAPI auto-offloads to the anyio thread pool —
    # the request path is pure local I/O (DuckDB reads + filesystem
    # stat()) and uses a sync DuckDB cursor.
    t0 = time.monotonic()
    # Bookkeeping identity only — a restricted principal (co-session /
    # agent-session) has no ``.get``, and both audit writes below sit inside
    # an ``except Exception`` that would swallow the AttributeError and drop
    # the row. Never an authorization input.
    audit_user_id, _audit_email = identity_for_audit(user)
    try:
        surface = "mcp" if request.query_params.get("surface") == "mcp" else "cli"
        result = build_catalog(conn, user, surface)
        body = encode_catalog(result)
        try:
            audit_repo().log(
                user_id=audit_user_id,
                action="catalog.list",
                resource="catalog",
                params={
                    "rows_returned": len(result.get("tables", [])),
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                },
                result="success",
                client_kind=client_kind_from_user(user),
            )
        except Exception:
            logger.exception("audit_log write failed for catalog.list; continuing")
        return Response(content=body, media_type="application/json")
    except Exception as exc:
        try:
            audit_repo().log(
                user_id=audit_user_id,
                action="catalog.list",
                resource="catalog",
                params={"error": str(exc)[:200], "duration_ms": int((time.monotonic() - t0) * 1000)},
                result=f"error.{type(exc).__name__}",
                client_kind=client_kind_from_user(user),
            )
        except Exception:
            logger.exception("audit_log write failed on error path for catalog.list; continuing")
        raise
