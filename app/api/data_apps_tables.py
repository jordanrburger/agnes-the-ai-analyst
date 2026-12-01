"""REST surface for app-owned tables (hosted data apps write-back).

Endpoints:

  - ``GET    /api/data-apps/{slug}/tables``               — list declared tables
  - ``GET    /api/data-apps/{slug}/tables/{table}``        — one table's declaration + stats
  - ``PUT    /api/data-apps/{slug}/tables/{table}``        — declare or additively evolve
  - ``POST   /api/data-apps/{slug}/tables/{table}/rows``   — append a batch of rows
  - ``DELETE /api/data-apps/{slug}/tables/{table}``        — delete a declared table
  - ``POST   /api/data-apps/compact-tables``               — nightly compaction sweep (admin/scheduler)

RBAC: owner, Admin, or the app's OWN ``data-app:<slug>`` service token may
reach every route above except ``DELETE`` (service tokens never delete — see
``_authorize``) and ``compact-tables`` (``require_admin`` only — the
scheduler's bearer resolves to a synthetic Admin, same shape as
``reap_idle_data_apps`` in ``app/api/data_apps.py``). An agent the app names
on its agent list may only append rows (``agent_data_app_access`` switch).
A caller holding only a
``resource_grants`` view grant on the app is refused here even though it can
view the app itself — this surface manages the app's OWN data, not a
viewer's read access to it. All mutating routes go through
``src.data_apps.tables_service``, which does the actual
validation/persistence/audit; this module's job is authorization and mapping
typed exceptions to HTTP responses.

``compact-tables`` is a maintenance sweep over EVERY declared table across
EVERY app (no per-app RBAC to check — Admin only), so it talks to
``src.data_apps.tables_store`` directly rather than through
``tables_service`` (which is scoped to one app's declaration).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import (
    _effective_config,
    _feature_gate,
    _get_row_or_404,
    _reject_linked,
    _require_app_editor,
)
from app.auth.access import is_user_admin, require_admin
from app.auth.dependencies import get_current_user, reject_keboola_header_credential
from app.auth.pat_resolver import DATA_APP_SERVICE_SCOPE_PREFIX
from app.auth.rate_limit import limiter as _rate_limiter
from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal
from app.utils import get_data_dir
from src.audit_helpers import log_safe
from src.data_apps import files_service, tables, tables_service, tables_store, views_service
from src.data_apps.identity import service_account_of
from src.repositories import data_app_tables_repo, data_apps_repo, users_repo

logger = logging.getLogger(__name__)

# Viewer identity (#2383): `verify_viewer_assertion` checks the raw
# `X-Agnes-Viewer` header an app forwards as ``viewer_assertion`` (owner-mode
# attribution — the app owner could forge it, it never authorizes anything),
# while a viewer-mode app authenticates the write itself with the viewer data
# token, which `pat_resolver` resolves to a `DataAppViewerPrincipal` (verified
# identity). Imported as a plain module-level name so tests can monkeypatch
# this exact attribute.
from app.auth.data_app_viewer import verify_viewer_assertion

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])


class _DeclareTableBody(BaseModel):
    columns: list[dict[str, Any]] = []
    primary_key: list[str] | None = None
    description: str | None = None


class _AppendRowsBody(BaseModel):
    # `list[Any]`, not `list[dict]`: a non-object element must reach
    # `tables.validate_rows` and come back as the typed `invalid_row` error
    # (with its row index), not as FastAPI's generic body-validation 422.
    rows: list[Any] = []
    viewer_assertion: str | None = None
    # Optional client-chosen key (per table, ≤128 chars of `[A-Za-z0-9._:@-]`)
    # that makes the append safe to retry: the same key replays the earlier
    # part (`"replayed": true`) instead of writing the rows again. Validated
    # by the service (`invalid_idempotency_key`, 422), not by pydantic, so the
    # error is the typed one every other rows error uses.
    idempotency_key: str | None = None


def _token_payload(request: Request) -> dict:
    """The current request's verified JWT payload, or ``{}``.

    Stashed by ``app.auth.pat_resolver.resolve_token_to_user`` on every
    successful PAT/session resolution (``_stash_payload``) — reading it back
    here avoids re-verifying the bearer token a second time just to look at
    its ``scope`` claim.
    """
    return getattr(request.state, "token_payload", None) or {}


def _pin_service_scope(request: Request, slug: str) -> None:
    """A ``data-app:<slug'>`` service token may only ever act on ITS OWN app.

    ``resolve_token_to_user`` already resolves a service token to its
    owner's plain user dict — the very same dict a browser session or a
    scopeless PAT resolves to — so without this check an app owned by a
    prolific admin/analyst could reach every OTHER app that same owner also
    owns, service token included. A non-service-token caller (no ``scope``
    claim, or one not prefixed ``data-app:``) is unaffected.
    """
    scope = _token_payload(request).get("scope") or ""
    if scope.startswith(DATA_APP_SERVICE_SCOPE_PREFIX) and scope != f"{DATA_APP_SERVICE_SCOPE_PREFIX}{slug}":
        raise HTTPException(status_code=403, detail="forbidden")


def _via_for(request: Request) -> str:
    scope = _token_payload(request).get("scope") or ""
    return "service_token" if scope.startswith(DATA_APP_SERVICE_SCOPE_PREFIX) else "pat"


def _is_bound_app_token(request: Request, user: Any, row: dict) -> bool:
    return _via_for(request) == "service_token" and service_account_of(row) == user.get("id")


def _authorize(request: Request, user: Any, row: dict, slug: str, *, allow_viewer: bool) -> tuple[str, str | None, str]:
    """Resolve the caller against ``row`` and return ``(via, submitted_by, actor_id)``.

    ``allow_viewer=True`` (ONLY the ``POST .../rows`` append route) additionally
    accepts two restricted principals. A ``DataAppViewerPrincipal`` (a
    viewer-mode app writing with the viewer data token,
    `app/auth/data_app_viewer.py`) pinned to THIS exact app: both ``slug`` and
    ``app_id`` must match, so a token minted for app A can never write to app
    B's tables even if the slug was reused. An ``AgentPrincipal`` the app
    names on its agent list, under the ``agent_data_app_access`` switch, when
    both the agent's owner and the person driving the run can edit the app
    (``views_service.agent_may_append_tables``). Declarations and stats are
    owner/Admin/collaborator reads (docs/RBAC.md) and schema management is an
    app-level action the app performs with its own service token, so
    list/show/declare/delete refuse every principal. The principal branches
    run BEFORE ``_require_app_editor``, which indexes ``user["id"]`` and would
    crash on the frozen dataclass.
    """
    if isinstance(user, AgentPrincipal):
        if not (allow_viewer and views_service.agent_may_append_tables(row, user)):
            raise HTTPException(status_code=403, detail="forbidden")
        return "agent", f"agent:{user.agent_id}", user.owner_user_id

    if isinstance(user, PRINCIPAL_TYPES):
        if not allow_viewer:
            raise HTTPException(status_code=403, detail="forbidden")
        if not (getattr(user, "slug", None) == slug and getattr(user, "app_id", None) == row["id"]):
            raise HTTPException(status_code=403, detail="forbidden")
        viewer_user_id = getattr(user, "viewer_user_id", None)
        if not viewer_user_id:
            raise HTTPException(status_code=403, detail="forbidden")
        submitted_by = getattr(user, "viewer_email", None) or (users_repo().get_by_id(viewer_user_id) or {}).get(
            "email"
        )
        return "viewer_token", submitted_by, viewer_user_id

    _pin_service_scope(request, slug)
    if not _is_bound_app_token(request, user, row):
        _require_app_editor(user, row)
    _reject_linked(row)
    return _via_for(request), None, user["id"]


def _schema_error_status(code: str) -> int:
    return 422


def _rows_error_status(code: str) -> int:
    return 413 if code in ("too_many_rows", "request_too_large") else 422


@router.get("/{slug}/tables")
async def list_data_app_tables(slug: str, request: Request, user: Any = Depends(get_current_user)):
    _feature_gate()
    row = _get_row_or_404(slug, user=user, allow_trashed=True)
    _authorize(request, user, row, slug, allow_viewer=False)
    tables_out = await run_in_threadpool(tables_service.list_tables, row["id"])
    return {"tables": tables_out}


@router.get("/{slug}/tables/{table}")
async def get_data_app_table(slug: str, table: str, request: Request, user: Any = Depends(get_current_user)):
    _feature_gate()
    row = _get_row_or_404(slug, user=user, allow_trashed=True)
    _authorize(request, user, row, slug, allow_viewer=False)
    decl = await run_in_threadpool(tables_service.get_table, row["id"], table)
    if decl is None:
        raise HTTPException(status_code=404, detail="table_not_declared")
    return decl


@router.put("/{slug}/tables/{table}", dependencies=[Depends(reject_keboola_header_credential)])
async def declare_data_app_table(
    slug: str,
    table: str,
    payload: _DeclareTableBody,
    request: Request,
    user: Any = Depends(get_current_user),
):
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _via, _submitted_by, actor_id = _authorize(request, user, row, slug, allow_viewer=False)
    limits = tables_service.TableLimits.from_config(_effective_config())
    declaration = {
        "columns": payload.columns,
        "primary_key": payload.primary_key,
        "description": payload.description,
    }
    try:
        result = await run_in_threadpool(
            tables_service.declare_table,
            row,
            table,
            declaration,
            actor_id=actor_id,
            declared_via="api",
            limits=limits,
        )
    except tables.SchemaError as exc:
        raise HTTPException(
            status_code=_schema_error_status(exc.code), detail={"error": exc.code, **exc.detail}
        ) from exc
    except tables.SchemaConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={"error": "schema_incompatible", "conflicts": exc.conflicts, "removals": exc.removals},
        ) from exc
    except tables_service.TableIdTaken as exc:
        raise HTTPException(status_code=409, detail={"error": "table_id_taken", "view": exc.view}) from exc
    except tables_service.QuotaExceeded as exc:
        raise HTTPException(status_code=409, detail={"error": exc.code, **exc.detail}) from exc

    return JSONResponse(status_code=201 if result["created"] else 200, content=result)


@router.post("/{slug}/tables/{table}/rows", dependencies=[Depends(reject_keboola_header_credential)])
@_rate_limiter.limit("120/minute")
async def append_data_app_table_rows(
    request: Request,
    slug: str,
    table: str,
    payload: _AppendRowsBody,
    user: Any = Depends(get_current_user),
):
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    via, submitted_by, actor_id = await run_in_threadpool(_authorize, request, user, row, slug, allow_viewer=True)

    limits = tables_service.TableLimits.from_config(_effective_config())

    # `tables_max_request_bytes` caps the request as RECEIVED as well as the
    # normalized rows `tables.validate_rows` re-serializes: a body whose
    # declared length already exceeds the cap is refused here without
    # depending on how the payload compresses once re-encoded.
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > limits.max_request_bytes:
        raise HTTPException(
            status_code=413,
            detail={"error": "request_too_large", "max_bytes": limits.max_request_bytes},
        )

    if payload.viewer_assertion:
        # Always verified when supplied — a bad assertion is a 422, never a
        # silent fall-back to an anonymous row. A viewer-token caller already
        # carries a VERIFIED identity, which the (owner-forgeable) assertion
        # must not override.
        claims = verify_viewer_assertion(row, payload.viewer_assertion)
        if claims is None:
            raise HTTPException(status_code=422, detail="invalid_viewer_assertion")
        if via not in ("viewer_token", "agent"):
            submitted_by = claims.get("email")

    try:
        result = await run_in_threadpool(
            tables_service.append_rows,
            row,
            table,
            payload.rows,
            submitted_by=submitted_by,
            actor_id=actor_id,
            via=via,
            limits=limits,
            idempotency_key=payload.idempotency_key,
            agent_id=user.agent_id if isinstance(user, AgentPrincipal) else None,
        )
    except tables_service.TableNotDeclared as exc:
        raise HTTPException(status_code=404, detail="table_not_declared") from exc
    except tables.SchemaError as exc:
        raise HTTPException(status_code=_rows_error_status(exc.code), detail={"error": exc.code, **exc.detail}) from exc
    except tables_service.IdempotencyKeyConflict as exc:
        raise HTTPException(status_code=409, detail={"error": "idempotency_key_conflict"}) from exc
    except tables_service.QuotaExceeded as exc:
        raise HTTPException(status_code=413, detail={"error": exc.code, **exc.detail}) from exc
    except tables_service.TooFragmented as exc:
        raise HTTPException(status_code=429, detail={"error": "too_fragmented", "table": exc.table}) from exc
    except tables_store.RowCastError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "row_cast_failed",
                "row_index": exc.row_index,
                "column": exc.column,
                "message": exc.message,
            },
        ) from exc
    return result


@router.delete("/{slug}/tables/{table}", status_code=204, dependencies=[Depends(reject_keboola_header_credential)])
async def delete_data_app_table(slug: str, table: str, request: Request, user: Any = Depends(get_current_user)):
    _feature_gate()
    if isinstance(user, PRINCIPAL_TYPES):
        # DELETE never accepts a viewer principal, pinned or otherwise.
        raise HTTPException(status_code=403, detail="forbidden")

    app_row = data_apps_repo().get_by_slug(slug, include_trashed=True)
    if app_row is not None and app_row.get("trashed_at") is not None:
        from app.auth.elevation import admin_reach

        if user["id"] != app_row["owner_user_id"] and not admin_reach(user):
            raise HTTPException(status_code=404, detail="data_app_not_found")
        raise HTTPException(
            status_code=409,
            detail={"error": "data_app_trashed", "message": "The app is in trash. Restore it first."},
        )
    if app_row is not None and app_row.get("state") != "linked_hidden":
        _pin_service_scope(request, slug)
        _require_app_editor(user, app_row)
        if _token_payload(request).get("scope", "").startswith(DATA_APP_SERVICE_SCOPE_PREFIX):
            raise HTTPException(status_code=403, detail="service_token_cannot_delete")
        _reject_linked(app_row)
        app_id = app_row["id"]
        if data_app_tables_repo().get_by_app_table(app_id, table) is None:
            # Slug reuse: the active app has no such table, but a declaration
            # left behind by a DELETED app that carried the same slug may — and
            # it still owns the unique view name, so the new app cannot declare
            # that table until the orphan is purged. Admin only: the orphan's
            # owner is gone, and the active app's owner is not its owner.
            orphan = data_app_tables_repo().get_by_slug_table(slug, table)
            if orphan is not None and orphan["app_id"] != app_id:
                if not is_user_admin(user["id"]):
                    raise HTTPException(status_code=404, detail="table_not_declared")
                app_id = orphan["app_id"]
    else:
        # Orphan purge: the app row is gone (or soft-hidden) but its table
        # declaration survives — admin only, since there is no owner left to
        # authorize against.
        orphan = data_app_tables_repo().get_by_slug_table(slug, table)
        if orphan is None or not is_user_admin(user["id"]):
            raise HTTPException(status_code=404, detail="data_app_not_found")
        app_id = orphan["app_id"]

    try:
        await run_in_threadpool(tables_service.delete_table, app_id, table, actor_id=user["id"])
    except tables_service.TableNotDeclared as exc:
        raise HTTPException(status_code=404, detail="table_not_declared") from exc
    except tables_service.TableInDataPackages as exc:
        raise HTTPException(
            status_code=409,
            detail={"error": "table_in_data_packages", "packages": _packages_visible_to(user, exc.packages)},
        ) from exc


def _packages_visible_to(user: Any, packages: list[dict]) -> list[dict]:
    from app.resource_types import ResourceType
    from app.services.stack_resolver import StackResolver

    if not is_user_admin(user["id"]):
        visible = {e.id for e in StackResolver().browse(user["id"], ResourceType.DATA_PACKAGE)}
        packages = [p for p in packages if p["id"] in visible]
    return [{"id": p["id"], "slug": p["slug"], "name": p["name"]} for p in packages]


def _compact_one_table(repo: Any, row: dict, limits: Any, extracts_dir: Path) -> tuple[str, dict]:
    """Compact a single declared table's old parquet parts. Plain sync code —
    the caller runs this in the threadpool. Returns ``("compacted", {...})``
    or ``("skipped", {...})``; anything else (a genuine failure) raises, and
    the caller's per-row ``try/except`` folds it into ``errors`` instead of
    aborting the sweep.
    """
    view = row["view_name"]
    base = {"app_id": row["app_id"], "table": row["table_name"], "view": view}
    source_dir = tables_store.source_dir_for(extracts_dir, row["source_name"])

    # Cheap pre-check on the stored counter (skips the lock entirely for a
    # table known to be huge)...
    if row["size_bytes"] > limits.compact_max_bytes:
        return "skipped", {**base, "reason": "too_large"}

    try:
        with tables_store.table_lock(source_dir, view, blocking=False):
            # A previous sweep (or inline compaction) that crashed between
            # publishing its merged part and unlinking the inputs is finished
            # here; the durable counters then describe the OLD part set, so
            # they are recounted right away — even if this sweep goes on to
            # skip the table (too large, nothing old enough to merge).
            if tables_store.reconcile_compaction(source_dir, view):
                base["recovered"] = True
                row_count, size_bytes, _ = tables_service.resync_stats(row["id"], source_dir, view, compacted=True)
                tables_store.refresh_meta(source_dir, view, rows=row_count, size_bytes=size_bytes)
            # ...then the authoritative check on the LOCKED filesystem state:
            # the counter can lag the files (best-effort `_meta`/stats
            # refreshes, schema-part rewrites), and the cap exists to bound the
            # bytes this merge actually reads.
            if tables_store.dir_size_bytes(source_dir, view) > limits.compact_max_bytes:
                return "skipped", {**base, "reason": "too_large"}
            result = tables_store.compact_parts(source_dir, view, age_hours=limits.compact_after_hours)
            if result.merged_path is None:
                return "skipped", {**base, "reason": result.skipped_reason}

            row_count, size_bytes, part_count = tables_service.resync_stats(row["id"], source_dir, view, compacted=True)
            # Best-effort by design, same as `append_rows`'s own call — a
            # transient failure here just means `_meta`'s stats lag until the
            # next sweep; the declaration row above is already authoritative.
            tables_store.refresh_meta(source_dir, view, rows=row_count, size_bytes=size_bytes)
            return "compacted", {
                **base,
                "merged_parts": len(result.merged_parts),
                "row_count": row_count,
                "size_bytes": size_bytes,
                "part_count": part_count,
            }
    except tables_store.LockBusyError:
        return "skipped", {**base, "reason": "lock_busy"}


@router.post("/compact-tables")
async def compact_data_app_tables(user: dict = Depends(require_admin)):
    """Nightly (or manually-triggered) compaction sweep over EVERY declared
    app-owned table across every app — called by the scheduler
    (``services/scheduler/__main__.py``'s ``data-app-tables-compact`` row),
    whose bearer resolves to a synthetic Admin, same shape as
    ``reap_idle_data_apps``.

    A per-row ``try/except`` mirrors ``reap_idle_data_apps``: one table's
    failure never aborts the sweep. A table over
    ``tables_compact_max_bytes`` is skipped outright (``too_large``) rather
    than attempting a merge whose read-back verification would itself be
    expensive; a table whose lock is already held (a concurrent append) is
    skipped (``lock_busy``) rather than blocking — this sweep must never
    contend with a live append. One ``SyncOrchestrator().rebuild()`` runs
    after the loop, only if a rebuild is owed — at least one table actually
    compacted, or an earlier declare/append/delete left a durable
    pending-rebuild marker (``tables_service.rebuild_if_owed``) — so the
    master views pick up the new ``compact-*`` parts without a rebuild on
    every no-op nightly tick. ``rebuild_pending`` lists the sources still
    owed one after the sweep (non-empty only when the rebuild failed).
    """
    _feature_gate()
    limits = tables_service.TableLimits.from_config(_effective_config())
    extracts_dir = get_data_dir() / "extracts"

    repo = data_app_tables_repo()
    rows = await run_in_threadpool(repo.list_all)

    compacted: list[dict] = []
    skipped: list[dict] = []
    errors: list[dict] = []
    touched_sources: set[str] = set()

    for row in rows:
        try:
            kind, payload = await run_in_threadpool(_compact_one_table, repo, row, limits, extracts_dir)
        except Exception as exc:
            # Full diagnostics go to the server log; the response carries only
            # a stable, path-free error class so the API contract never leaks
            # filesystem paths or DuckDB diagnostics and never changes with
            # exception wording.
            logger.warning("compact-tables: %s failed: %s", row.get("view_name"), exc, exc_info=True)
            errors.append({"app_id": row.get("app_id"), "table": row.get("table_name"), "error": type(exc).__name__})
            continue
        (compacted if kind == "compacted" else skipped).append(payload)
        if kind == "compacted":
            touched_sources.add(row["source_name"])

    # One full rebuild if anything is OWED: a table compacted just now, or a
    # marker a failed declare/append/delete rebuild left behind (possibly in
    # a previous process). A failure keeps the markers and is reported as
    # `rebuild_pending`, never as success.
    rebuilt = await run_in_threadpool(tables_service.rebuild_if_owed, sorted(touched_sources))
    rebuild_pending = tables_service.pending_rebuild_sources()

    orphan_files = await run_in_threadpool(_purge_orphaned_files)

    log_safe(
        user_id=user["id"],
        action="data_app.tables_compact",
        resource="data_app:*",
        params={
            "compacted": len(compacted),
            "skipped": len(skipped),
            "errors": len(errors),
            "rebuilt": rebuilt,
            "rebuild_pending": len(rebuild_pending),
            "orphan_files_deleted": orphan_files["deleted"],
            "orphan_files_failed": orphan_files["failed"],
        },
    )
    return {
        "compacted": compacted,
        "skipped": skipped,
        "errors": errors,
        "rebuilt": rebuilt,
        "rebuild_pending": rebuild_pending,
        "orphan_files": orphan_files,
    }


def _purge_orphaned_files() -> dict[str, int]:
    from src.repositories import RequiresPostgresBackend

    try:
        return files_service.purge_orphaned()
    except RequiresPostgresBackend:
        return {"deleted": 0, "failed": 0}
    except Exception as exc:  # noqa: BLE001
        logger.warning("compact-tables: orphaned file sweep failed: %s", exc)
        return {"deleted": 0, "failed": 0}
