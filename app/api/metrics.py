"""Metrics API endpoints — CRUD for metric definitions stored in DuckDB."""

import json
from typing import Any, List, Literal, Optional

import duckdb
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, model_validator

from app.api.metric_catalog_models import MetricCatalog, MetricDetail
from app.auth.access import require_admin
from app.markdown_render import render_plain, stores_html
from app.auth.dependencies import get_current_user, _get_db

from src.audit_helpers import client_kind_from_user, log_safe
from src.metric_yaml import (
    DIRECTORY_IMPORT_SOURCE,
    UPLOAD_SOURCE,
    MetricDocument,
    is_directory_import_location,
    split_upload_name,
)
from src.rbac import get_accessible_tables
from src.request_memo import memoized, request_memo_scope
from src.repositories import (
    metric_repo,
    table_registry_repo,
)
from src.semantic.metric_approval import approval_block

router = APIRouter(tags=["metrics"])


def plain_description(metric: dict) -> str:
    """``metric``'s description flattened to plain text.

    ``metric_definitions.description`` holds two dialects — see
    :func:`app.markdown_render.stores_html`. Every surface that RENDERS it needs it
    flattened first, and doing that server-side keeps the markdown/sanitizer
    dependencies out of the CLI wheel, which has its own clean-install CI job
    to stay thin.
    """
    return render_plain(metric.get("description"), html_source=stores_html(metric))


def with_description_text(metric: dict) -> dict:
    """``metric`` plus a ``description_text`` projection of its description.

    The raw column travels unchanged alongside it, so a JSON consumer that
    wants the stored source keeps getting it.
    """
    return {**metric, "description_text": plain_description(metric)}


def decode_json_objects(metric: dict) -> dict:
    out = dict(metric)
    for key in ("sql_variants", "validation"):
        if key not in out:
            continue
        value = out[key]
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = None
            if not isinstance(value, dict):
                value = None
        out[key] = value
    return out


def _metric_table_names(metric: dict) -> List[str]:
    """Table_registry view NAMEs this metric depends on — the single-table
    ``table_name`` or the relationship-JOIN ``tables`` list."""
    tables = metric.get("tables") or []
    if tables:
        return list(tables)
    name = metric.get("table_name")
    return [name] if name else []


def _first_inaccessible_table(metric: dict, allowed: Optional[set]) -> Optional[str]:
    """Id of the first table (of ``metric``'s ``table_name``/``tables``) the
    caller can't access, or ``None`` if the caller can access all of them
    (or the metric references no table at all — nothing to gate).

    ``allowed=None`` means "all" (admin / no stack gating).

    ``table_name``/``tables`` store the DuckDB VIEW NAME (``table_registry
    .name``), not the id — those can differ (e.g. name "Orders EU" slugifies
    to id "orders_eu"), so each name is resolved via ``get_by_name`` before
    checking membership in ``allowed`` (which is id-keyed). An unresolvable
    name (registry row missing) is treated as inaccessible, fail-closed.
    """
    if allowed is None:
        return None
    repo = table_registry_repo()
    for name in _metric_table_names(metric):
        row = memoized(("metric_table_by_name", name), lambda name=name: repo.get_by_name(name))
        table_id = row.get("id") if row else None
        if table_id is None or table_id not in allowed:
            return table_id or name
    return None


def metric_not_shared_message(metric_id: str) -> str:
    return f"Metric '{metric_id}' reads data that is not shared with you. Ask an admin to share it with one of your groups."


MANUAL_SOURCE = "manual"


class MetricCreate(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _refuse_source(cls, data: Any) -> Any:
        if isinstance(data, dict) and "source" in data:
            raise ValueError("'source' is set by the server from the route and cannot be supplied")
        return data

    id: str
    name: str
    display_name: str
    category: str
    sql: str
    description: Optional[str] = None
    type: str = "sum"
    unit: Optional[str] = None
    grain: str = "monthly"
    table_name: Optional[str] = None
    tables: Optional[List[str]] = None
    expression: Optional[str] = None
    time_column: Optional[str] = None
    dimensions: Optional[List[str]] = None
    filters: Optional[List[str]] = None
    synonyms: Optional[List[str]] = None
    notes: Optional[List[str]] = None
    sql_variants: Optional[dict] = None
    validation: Optional[dict] = None


@router.get(
    "/api/metrics",
    response_model=MetricCatalog,
    response_model_exclude_unset=True,
    dependencies=[Depends(request_memo_scope)],
)
def list_metrics(
    request: Request,
    category: Optional[str] = None,
    view: Literal["full", "summary"] = "full",
    include: Optional[str] = None,
    q: Optional[str] = None,
    domain: Optional[List[str]] = Query(None),
    source: Optional[List[str]] = Query(None),
    model: Optional[List[str]] = Query(None),
    no_model: bool = False,
    owner: Optional[Literal["mine", "unassigned", "all"]] = None,
    state: Optional[Literal["approved", "lapsed", "none"]] = None,
    preset: Optional[Literal["attention"]] = None,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """List all metric definitions, optionally filtered by category.

    RBAC-gated (#953): a metric whose ``table_name``/``tables`` reference a
    table the caller can't access via their Data Package stack is silently
    omitted — same fail-closed filtering convention as the table catalog
    (see ``app/api/knowledge_search.py``). Admin sees everything.

    Opt-in catalog mode: ``view=summary`` returns rows without SQL or contract plus
    facet counts over the readable set; ``include=approval`` adds each row's
    ``approval`` block and ``capabilities``; ``q``, ``domain``, ``source``,
    ``model`` (a readable model's slug), ``no_model`` (only metrics no readable model declares), ``owner`` (mine, unassigned, all), ``state`` and ``preset=attention`` narrow
    the rows; ``domain``, ``source`` and ``model`` may repeat, OR within one. Governance filters are ignored on the DuckDB backend, where rows
    carry ``approval.state`` ``unavailable``.
    """
    from app.instance_config import get_metric_governance_enabled

    if not get_metric_governance_enabled():
        include, owner, state, preset = None, None, None, None
    if view != "full" or include or any((q, domain, source, model, no_model, owner, state, preset)):
        from app.api.metric_catalog import build_catalog

        return build_catalog(
            request,
            user,
            conn,
            category=category,
            view=view,
            include={part.strip() for part in (include or "").split(",") if part.strip()},
            q=q,
            domain=domain,
            source=source,
            model=model,
            no_model=no_model,
            owner=owner,
            state=state,
            preset=preset,
        )
    repo = metric_repo()
    metrics = repo.list(category=category)
    accessible_ids = get_accessible_tables(user, conn)
    allowed = None if accessible_ids is None else set(accessible_ids)
    metrics = [with_description_text(m) for m in metrics if _first_inaccessible_table(m, allowed) is None]
    return {"metrics": metrics, "count": len(metrics)}


@router.get(
    "/api/metrics/{metric_id:path}",
    response_model=MetricDetail,
    response_model_exclude_unset=True,
    dependencies=[Depends(request_memo_scope)],
)
def get_metric(
    metric_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Get a single metric definition by ID.

    RBAC-gated (#953): 404 if the metric doesn't exist; 403
    (``metric_not_shared_message``, naming only the metric id) if it exists
    but the caller lacks access to (any of) its table(s).
    """
    repo = metric_repo()
    metric = repo.get(metric_id)
    if metric is None:
        raise HTTPException(status_code=404, detail=f"Metric '{metric_id}' not found")

    accessible_ids = get_accessible_tables(user, conn)
    allowed = None if accessible_ids is None else set(accessible_ids)
    if _first_inaccessible_table(metric, allowed) is not None:
        raise HTTPException(status_code=403, detail=metric_not_shared_message(metric_id))
    from app.instance_config import get_metric_governance_enabled

    if not get_metric_governance_enabled():
        return with_description_text(decode_json_objects(metric))
    from app.api.metric_catalog import detail_extras

    from app.api.certified_queries import can_see_reference

    block = approval_block(metric, lambda cert: cert is not None and can_see_reference(user, cert))
    return {
        **with_description_text(decode_json_objects(metric)),
        "approval": block,
        **detail_extras(metric, block, request, user, conn),
    }


@router.post("/api/admin/metrics", status_code=201)
async def create_or_update_metric(
    body: MetricCreate,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Create or update a metric definition (admin only)."""
    repo = metric_repo()
    metric = repo.create(
        id=body.id,
        name=body.name,
        display_name=body.display_name,
        category=body.category,
        sql=body.sql,
        description=body.description,
        type=body.type,
        unit=body.unit,
        grain=body.grain,
        table_name=body.table_name,
        tables=body.tables,
        expression=body.expression,
        time_column=body.time_column,
        dimensions=body.dimensions,
        filters=body.filters,
        synonyms=body.synonyms,
        notes=body.notes,
        sql_variants=body.sql_variants,
        validation=body.validation,
        source=MANUAL_SOURCE,
    )
    return metric


@router.delete("/api/admin/metrics/{metric_id:path}", status_code=204)
async def delete_metric(
    metric_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Delete a metric definition by ID (admin only)."""
    repo = metric_repo()
    deleted = repo.delete(metric_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Metric '{metric_id}' not found")
    _drop_governance(metric_id, user)
    from src.record_route import forget_source_record

    await run_in_threadpool(forget_source_record, "metric", metric_id)


def _drop_governance(metric_id: str, user: dict) -> None:
    from src.repositories import (
        RequiresPostgresBackend,
        metric_approvals_repo,
        metric_execution_policies_repo,
        metric_owners_repo,
        metric_reference_links_repo,
    )

    try:
        metric_execution_policies_repo().delete(metric_id)
        revoked = metric_approvals_repo().revoke_active(metric_id, user["id"], "metric deleted")
        metric_reference_links_repo().delete(metric_id)
        owner = metric_owners_repo().get(metric_id)
        if owner:
            metric_owners_repo().delete(metric_id)
    except RequiresPostgresBackend:
        return
    if revoked:
        log_safe(
            user_id=user.get("id"),
            action="metric.revoke",
            resource=f"metric:{metric_id}"[:256],
            params={"approval_ids": revoked, "reason": "metric_deleted"},
            result="success",
            client_kind=client_kind_from_user(user),
        )
    if owner:
        log_safe(
            user_id=user.get("id"),
            action="metric.owner_remove",
            resource=f"metric:{metric_id}"[:256],
            params={"previous_owner_user_id": owner["owner_user_id"], "reason": "metric_deleted"},
            result="success",
            client_kind=client_kind_from_user(user),
        )


@router.post("/api/admin/metrics/import", status_code=200)
async def import_metrics(
    file: list[UploadFile] = File(...),
    mode: Literal["upload", "directory"] = Form("upload"),
    dry_run: bool = Form(False),
    prune: bool = Form(False),
    source_ref: str | None = Form(None),
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Import metrics from uploaded YAML files (admin only).

    Send one or more `file` parts. A part's filename may carry a directory
    (`revenue/mrr.yml`); a metric with no `category` of its own takes that
    directory name, exactly as `agnes admin metrics import` does.

    `mode=upload` (default) stamps `web_upload`, a writer `prune` never touches.
    `mode=directory` is a directory sync: it stamps `yaml_import` like the CLI
    and only parts shaped `<dir>/<file>.yml` are read. `prune` and `source_ref`
    belong to that mode and are refused without it. `prune` treats the parts
    sent as the WHOLE export directory: every `yaml_import` metric of the same
    `source_ref` that the upload does not name is deleted, so send the complete
    directory and run `dry_run` first. A file that cannot be read as metrics
    refuses the prune. `dry_run` reports what would change and writes nothing.
    Files the import did not read are returned under `skipped`; files that held
    no readable metric, or an entry without a `name`, under `unreadable`.
    """
    if (prune or source_ref) and mode != "directory":
        raise HTTPException(status_code=422, detail="'prune' and 'source_ref' require mode=directory")

    documents: list[MetricDocument] = []
    skipped: list[str] = []
    for part in file:
        parts = split_upload_name(part.filename or "")
        label = "/".join(parts) or part.filename or "(unnamed)"
        location_ok = is_directory_import_location(parts) if mode == "directory" else 0 < len(parts) <= 2
        if not location_ok:
            skipped.append(label)
            continue
        raw = await part.read()
        try:
            text: str | None = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        documents.append(MetricDocument(label=label, directory=parts[-2] if len(parts) > 1 else "", text=text))

    def audit_prune(metric_id: str) -> None:
        log_safe(
            user_id=user.get("id"),
            action="metrics.prune",
            resource=f"metric:{metric_id}"[:256],
            params={"source_ref": source_ref},
            result="attempted",
            client_kind=client_kind_from_user(user),
        )

    try:
        report = metric_repo().reconcile_documents(
            documents,
            origin="the upload",
            source=DIRECTORY_IMPORT_SOURCE if mode == "directory" else UPLOAD_SOURCE,
            source_ref=source_ref,
            prune=prune,
            dry_run=dry_run,
            on_delete=audit_prune,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not report["written"]:
        raise HTTPException(
            status_code=400,
            detail=(
                "No metrics could be read from the upload. Each metric needs a `name` and a `category`, "
                "given in the file or as the directory in the part's filename (e.g. revenue/mrr.yml). "
                f"Unreadable: {report['unreadable']}; skipped: {skipped}"
            ),
        )

    return {
        "status": "dry_run" if dry_run else "imported",
        "count": len(report["written"]),
        "added": report["added"],
        "updated": report["updated"],
        "adopted": report["adopted"],
        "deleted": report["deleted"],
        "unreadable": report["unreadable"],
        "skipped": skipped,
    }
