from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import duckdb
from pydantic import BaseModel

from app.web.semantic_layer_view import (
    agnes_extension_payload,
    is_imported,
    metric_expressions,
    model_constraints,
    model_glossary,
    model_of,
    object_counts,
    source_label,
    warehouse_only_metric_count,
)
from src.semantic.dialect import is_unknown_dialect_metric, model_metrics
from src.semantic.powerbi_context import import_notes
from src.rbac import can_access_table
from src.semantic.projection import (
    RegistrySnapshot,
    dataset_links_active,
    dataset_table_status,
    load_dataset_links,
)

SEMANTIC_LAYER_TABS = ("datasets", "metrics", "constraints", "relationships", "glossary")

OverviewTab = Literal["datasets", "metrics", "constraints", "relationships", "glossary"]


class SemanticModelNotFound(Exception):
    pass


def _text(value: object) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _timestamp(value: object) -> str | None:
    if value is None or value == "":
        return None
    isoformat = getattr(value, "isoformat", None)
    return isoformat() if callable(isoformat) else str(value)


class SemanticOverviewCounts(BaseModel):
    datasets: int
    metrics: int
    constraints: int
    relationships: int
    glossary: int


class SemanticOverviewDatasetTable(BaseModel):
    status: Literal["linked", "unmapped"]
    table_id: str | None = None
    via: Literal["manual", "automatic"] | None = None
    reason: str | None = None


class SemanticOverviewDataset(BaseModel):
    name: str
    source: str | None = None
    description: str | None = None
    field_count: int
    table: SemanticOverviewDatasetTable | None = None


class SemanticOverviewMetric(BaseModel):
    name: str
    description: str | None = None
    dialects: list[str]
    dataset: str | None = None


class SemanticOverviewConstraint(BaseModel):
    name: str
    constraint_type: str | None = None
    rule: str
    severity: str
    metrics: list[str]


class SemanticOverviewRelationship(BaseModel):
    name: str
    from_name: str
    to_name: str
    from_columns: list[str]
    to_columns: list[str]
    from_linkable: bool
    to_linkable: bool


class SemanticOverviewGlossaryTerm(BaseModel):
    term: str
    definition: str | None = None
    see_also: list[str]


class SemanticModelOverview(BaseModel):
    slug: str
    model_id: str | None = None
    model_name: str
    description: str | None = None
    source: str | None = None
    source_label: str
    is_imported: bool
    sync_mode: str
    detached_at: str | None = None
    source_missing_since: str | None = None
    source_changed_since_detach: bool
    status: str | None = None
    validation_errors: list[Any]
    detach_available: bool
    dataset_links_enabled: bool = False
    active_tab: OverviewTab
    q: str
    counts: SemanticOverviewCounts
    warehouse_only_metric_count: int
    import_notes: list[str] = []
    datasets: list[SemanticOverviewDataset]
    metrics: list[SemanticOverviewMetric]
    constraints: list[SemanticOverviewConstraint]
    relationships: list[SemanticOverviewRelationship]
    glossary: list[SemanticOverviewGlossaryTerm]


@dataclass
class OverviewView:
    row: dict
    model: dict
    active_tab: str
    datasets: list[dict]
    metrics: list[dict]
    constraints: list[dict]
    relationships: list[dict]
    glossary: list[dict]


def _metric_dataset_ref(metric: dict) -> Any:
    return (
        metric.get("dataset") if is_unknown_dialect_metric(metric) else agnes_extension_payload(metric).get("dataset")
    )


def _metric_dataset(metric: dict) -> str:
    return str(_metric_dataset_ref(metric) or "").lower()


def compute_overview_view(
    slug: str,
    *,
    tab: str,
    q: str,
    model_id: str,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
) -> OverviewView:
    from app.web.route_helpers import readable_model_for_link

    row = readable_model_for_link(slug, model_id, user, conn)
    if row is None:
        raise SemanticModelNotFound(f"Semantic model '{slug}' not found")

    active_tab = tab if tab in SEMANTIC_LAYER_TABS else "datasets"
    model = model_of(row)

    datasets = [d for d in model.get("datasets") or [] if isinstance(d, dict)]
    metrics = model_metrics(model)
    constraints = model_constraints(model)
    relationships = [r for r in model.get("relationships") or [] if isinstance(r, dict)]
    glossary = model_glossary(model)

    needle = q.strip().lower()
    if needle:
        if active_tab == "datasets":
            datasets = [d for d in datasets if needle in str(d.get("name") or "").lower()]
        elif active_tab == "metrics":
            needle_dataset_sources = {
                str(d.get("source") or "").lower()
                for d in datasets
                if needle in str(d.get("name") or "").lower() or needle in str(d.get("source") or "").lower()
            }
            needle_dataset_sources.discard("")
            metrics = [
                m
                for m in metrics
                if needle in str(m.get("name") or "").lower()
                or needle in _metric_dataset(m)
                or _metric_dataset(m) in needle_dataset_sources
            ]
        elif active_tab == "constraints":
            constraints = [
                c
                for c in constraints
                if needle in str(c.get("name") or "").lower()
                or needle in " ".join(str(m) for m in (c.get("metrics") or [])).lower()
            ]
        elif active_tab == "relationships":
            relationships = [
                r
                for r in relationships
                if needle in str(r.get("name") or "").lower()
                or needle in str(r.get("from") or "").lower()
                or needle in str(r.get("to") or "").lower()
            ]
        elif active_tab == "glossary":
            glossary = [g for g in glossary if needle in str(g.get("term") or "").lower()]

    dataset_names_cf = {
        str(d.get("name") or "").casefold() for d in (model.get("datasets") or []) if isinstance(d, dict)
    }
    relationships = [
        {
            **r,
            "from_linkable": str(r.get("from") or "").casefold() in dataset_names_cf,
            "to_linkable": str(r.get("to") or "").casefold() in dataset_names_cf,
        }
        for r in relationships
    ]
    return OverviewView(
        row=row,
        model=model,
        active_tab=active_tab,
        datasets=datasets,
        metrics=metrics,
        constraints=constraints,
        relationships=relationships,
        glossary=glossary,
    )


def overview_header_context(view: OverviewView, slug: str) -> dict[str, Any]:
    from src.repositories import use_pg

    row = view.row
    model = view.model
    return {
        "model_name": row.get("name") or model.get("name") or slug,
        "model_description": row.get("description") or model.get("description"),
        "source": row.get("source"),
        "source_label": source_label(row.get("source")),
        "is_imported": is_imported(row.get("source")),
        "sync_mode": row.get("sync_mode") or "synced",
        "detached_at": row.get("detached_at"),
        "source_missing_since": row.get("source_missing_since"),
        "source_changed_since_detach": row.get("source_content_hash") is not None
        and row.get("source_content_hash") != row.get("detach_base_hash"),
        "status": row.get("status"),
        "validation_errors": row.get("validation_errors") or [],
        "pg_backend": use_pg(),
        "counts": object_counts(model),
        "warehouse_only_metric_count": warehouse_only_metric_count(row),
        "resolved_model_id": row.get("id"),
    }


def build_semantic_model_overview(
    slug: str,
    *,
    tab: str,
    q: str,
    model_id: str,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
) -> SemanticModelOverview:
    view = compute_overview_view(slug, tab=tab, q=q, model_id=model_id, user=user, conn=conn)
    header = overview_header_context(view, slug)
    links_enabled = dataset_links_active()
    links = load_dataset_links() if links_enabled else {}
    snapshot = RegistrySnapshot() if links_enabled else None

    def dataset_table(dataset: dict) -> SemanticOverviewDatasetTable | None:
        if not links_enabled:
            return None
        status = dataset_table_status(
            dataset,
            view.row.get("source") or "",
            model_id=header["resolved_model_id"],
            links=links,
            snapshot=snapshot,
        )
        table_id = status["table_id"]
        if table_id and not can_access_table(user, table_id, conn):
            table_id = None
        return SemanticOverviewDatasetTable(
            status=status["status"], table_id=table_id, via=status["via"], reason=status["reason"]
        )

    return SemanticModelOverview(
        slug=slug,
        model_id=header["resolved_model_id"],
        model_name=header["model_name"],
        description=_text(header["model_description"]),
        source=header["source"],
        source_label=header["source_label"],
        is_imported=header["is_imported"],
        sync_mode=header["sync_mode"],
        detached_at=_timestamp(header["detached_at"]),
        source_missing_since=_timestamp(header["source_missing_since"]),
        source_changed_since_detach=header["source_changed_since_detach"],
        status=header["status"],
        validation_errors=list(header["validation_errors"]),
        detach_available=header["pg_backend"],
        dataset_links_enabled=links_enabled,
        active_tab=view.active_tab,
        q=q,
        counts=SemanticOverviewCounts(**header["counts"]),
        warehouse_only_metric_count=header["warehouse_only_metric_count"],
        import_notes=import_notes(view.model),
        datasets=[
            SemanticOverviewDataset(
                name=str(d.get("name") or ""),
                source=_text(d.get("source")),
                description=_text(d.get("description")),
                field_count=len(d.get("fields") or []),
                table=dataset_table(d),
            )
            for d in view.datasets
        ],
        metrics=[
            SemanticOverviewMetric(
                name=str(m.get("name") or ""),
                description=_text(m.get("description")),
                dialects=[e["dialect"] for e in metric_expressions(m)],
                dataset=_text(_metric_dataset_ref(m)),
            )
            for m in view.metrics
        ],
        constraints=[
            SemanticOverviewConstraint(
                name=str(c.get("name") or ""),
                constraint_type=_text(c.get("constraint_type")),
                rule=str(c.get("rule") or ""),
                severity=str(c.get("severity") or "warning"),
                metrics=[str(m) for m in (c.get("metrics") or [])],
            )
            for c in view.constraints
        ],
        relationships=[
            SemanticOverviewRelationship(
                name=str(r.get("name") or ""),
                from_name=str(r.get("from") or ""),
                to_name=str(r.get("to") or ""),
                from_columns=[str(c) for c in (r.get("from_columns") or [])],
                to_columns=[str(c) for c in (r.get("to_columns") or [])],
                from_linkable=r["from_linkable"],
                to_linkable=r["to_linkable"],
            )
            for r in view.relationships
        ],
        glossary=[
            SemanticOverviewGlossaryTerm(
                term=str(g.get("term") or ""),
                definition=_text(g.get("definition")),
                see_also=[str(s) for s in (g.get("see_also") or [])],
            )
            for g in view.glossary
        ],
    )
