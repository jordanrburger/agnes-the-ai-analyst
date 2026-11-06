from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import quote

import duckdb
from pydantic import BaseModel

from app.auth.access import is_user_admin
from app.instance_config import get_metric_governance_enabled, get_studio_enabled
from app.web.semantic_layer_view import (
    DIRECT_LABEL,
    DeclaringModels,
    is_imported,
    model_dialects,
    model_of,
    object_counts,
    object_id,
    projected_metric_ids,
    source_label,
)
from app.web.semantic_layer_view import newest_by_slug as newest_rows_by_slug
from src.metric_urls import metric_path
from src.repositories import glossary_repo, metric_repo, semantic_source_repo

logger = logging.getLogger(__name__)

DIRECT_KEY = "direct"

SEMANTIC_LAYER_LIST_TABS = ("models", "all_metrics", "all_glossary")

SEMANTIC_LAYER_LIST_TAB_LABELS = {
    "models": "Semantic models",
    "all_metrics": "All metrics",
    "all_glossary": "All glossary",
}

GLOSSARY_COUNT_LIMIT = 500


def glossary_terms_count() -> int:
    return len(glossary_repo().list(limit=GLOSSARY_COUNT_LIMIT))


def glossary_count_label(count: int) -> str:
    return f"{GLOSSARY_COUNT_LIMIT}+" if count >= GLOSSARY_COUNT_LIMIT else str(count)


def can_author_semantic_model(user: dict, conn: duckdb.DuckDBPyConnection) -> bool:
    if is_user_admin(user["id"], conn):
        return True
    return get_studio_enabled()


def flat_facet(key: str, label: str, rows: list[dict], attr: str, labels: dict | None = None) -> tuple:
    counts: dict[str, int] = {}
    for r in rows:
        v = str(r.get(attr) or "")
        if v:
            counts[v] = counts.get(v, 0) + 1
    if len(counts) < 2:
        return ()
    opts = sorted(
        ((v, (labels or {}).get(v, v), n) for v, n in counts.items()),
        key=lambda o: str(o[1]).lower(),
    )
    return (key, label, opts)


def definition_is_rich(html: str) -> bool:
    body = re.sub(r"</?(?:p|br)\s*/?>", "", html or "", flags=re.IGNORECASE)
    return "<" in body


def document_metric_hrefs(readable_rows: list[dict]) -> dict[str, str]:
    try:
        hrefs: dict[str, str] = {}
        for slug, row in newest_rows_by_slug(readable_rows).items():
            for metric_id, metric_name in projected_metric_ids(row).items():
                hrefs[metric_id] = f"/semantic-layer/{quote(slug)}/{object_id('metric', quote(metric_name))}"
        return hrefs
    except Exception as e:  # noqa: BLE001
        logger.warning("/semantic-layer: metric → document link resolution failed: %s", e)
        return {}


def _sql_variants(raw: Any) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def build_semantic_layer_context(
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    *,
    tab: str = "models",
    source_ref: str | None = None,
) -> dict[str, Any]:
    from app.api.metrics import _first_inaccessible_table, stores_html
    from app.api.semantic_models import readable_semantic_model_rows
    from app.documentation import render_curated
    from app.markdown_render import render_plain
    from src.rbac import get_accessible_tables

    active_tab = tab if tab in SEMANTIC_LAYER_LIST_TABS else "models"

    readable_rows = readable_semantic_model_rows(user, conn, surface="/semantic-layer")
    newest_by_slug = newest_rows_by_slug(readable_rows)

    source_ref_filter = (source_ref or "").strip() or None
    src_row = None
    if source_ref_filter:
        try:
            src_row = semantic_source_repo().get(source_ref_filter)
        except Exception:  # noqa: BLE001
            src_row = None

    if source_ref_filter:
        pair = None
        if src_row:
            try:
                from src.semantic.transports import resolve_provenance

                pair = resolve_provenance(src_row)
            except (ValueError, KeyError):
                pair = None
        if pair is not None:
            label, ref = pair
            filtered_rows = [
                row for row in readable_rows if row.get("source") == label and row.get("source_ref") == ref
            ]
        else:
            filtered_rows = [row for row in readable_rows if row.get("source_ref") == source_ref_filter]
        models_by_slug = newest_rows_by_slug(filtered_rows)
    else:
        models_by_slug = newest_by_slug

    source_ref_name = source_ref_filter
    if source_ref_filter and src_row and src_row.get("name"):
        source_ref_name = str(src_row["name"])

    models = []
    for row in models_by_slug.values():
        model = model_of(row)
        models.append(
            {
                "id": row.get("id"),
                "slug": row["slug"],
                "name": row.get("name") or model.get("name") or row["slug"],
                "description": row.get("description") or model.get("description"),
                "dialects": model_dialects(model),
                "source": row.get("source"),
                "source_label": source_label(row.get("source")),
                "is_imported": is_imported(row.get("source")),
                "status": row.get("status"),
                "validation_errors": row.get("validation_errors") or [],
                "counts": object_counts(model),
            }
        )

    accessible_ids = get_accessible_tables(user, conn)
    allowed = None if accessible_ids is None else set(accessible_ids)
    visible_metrics = [m for m in metric_repo().list() if _first_inaccessible_table(m, allowed) is None]
    glossary_all = glossary_repo().list(limit=GLOSSARY_COUNT_LIMIT)
    glossary_count = len(glossary_all)

    declaring = DeclaringModels(newest_by_slug.values())
    model_titles = {slug: declaring.title(slug) for slug in declaring.slugs()}

    glossary_terms: list[dict] = []
    for t in glossary_all:
        term = str(t.get("term") or "")
        slugs = declaring.slugs_for_term(term)
        slug = slugs[0] if slugs else None
        definition_html = render_curated(t.get("definition"))
        glossary_terms.append(
            {
                **t,
                "letter": (term[:1] or "?").upper(),
                "definition_html": definition_html,
                "definition_text": render_plain(t.get("definition")),
                "facet_model": slug or DIRECT_KEY,
                "facet_source": str(t.get("source") or "manual"),
                "defined_in_label": (
                    DIRECT_LABEL
                    if not slug
                    else model_titles.get(slug, slug)
                    if len(slugs) == 1
                    else f"{model_titles.get(slug, slug)} +{len(slugs) - 1} more"
                ),
                "definition_rich": definition_is_rich(definition_html),
            }
        )
    glossary_terms.sort(key=lambda t: (t.get("term") or "").lower())

    term_names = {(t.get("term") or "").casefold() for t in glossary_terms}
    metric_names = {n.casefold() for m in visible_metrics for n in (m.get("display_name"), m.get("name")) if n}
    for t in glossary_terms:
        refs = []
        for ref in t.get("see_also") or []:
            label = str(ref).strip()
            if not label:
                continue
            key = label.casefold()
            kind = "term" if key in term_names else ("metric" if key in metric_names else "")
            refs.append({"label": label, "kind": kind})
        t["see_also_refs"] = refs
        t["has_more"] = bool(refs) or bool(t.get("definition_rich"))

    document_hrefs = document_metric_hrefs(readable_rows)
    rendered = []
    for m in visible_metrics:
        description_html = render_curated(m.get("description"), html_source=stores_html(m))
        rendered.append(
            {
                **m,
                "description_html": description_html,
                "description_text": render_plain(m.get("description"), html_source=stores_html(m)),
                "description_rich": definition_is_rich(description_html),
                "sql_variants": _sql_variants(m.get("sql_variants")),
                "model_href": document_hrefs.get(m.get("id")),
                "catalog_href": metric_path(str(m.get("id") or "")) if get_metric_governance_enabled() else None,
            }
        )
    for m in rendered:
        slug = declaring.slug_for_metric(str(m.get("id") or ""))
        m["facet_model"] = slug or DIRECT_KEY
        m["defined_in_label"] = model_titles.get(slug, "") if slug else DIRECT_LABEL
        m["facet_domain"] = "" if slug else str(m.get("category") or "")
        m["facet_source"] = str(m.get("source") or "manual")
    metric_rows = sorted(rendered, key=lambda m: str(m.get("display_name") or m.get("name") or "").lower())

    all_rows = (
        [dict(m, facet_kind="metric") for m in metric_rows]
        + [dict(t, facet_kind="term") for t in glossary_terms]
        + [
            {
                "facet_model": str(m.get("slug") or ""),
                "facet_domain": "",
                "facet_source": str(m.get("source") or "manual"),
                "facet_kind": "model",
            }
            for m in models
        ]
    )
    page_facets = [
        f
        for f in (
            flat_facet("model", "Model", all_rows, "facet_model", {**model_titles, DIRECT_KEY: DIRECT_LABEL}),
            flat_facet("domain", "Domain", all_rows, "facet_domain"),
            flat_facet("source", "Source", all_rows, "facet_source"),
        )
        if f
    ]

    tab_counts = {
        "models": len(models),
        "all_metrics": len(visible_metrics),
        "all_glossary": glossary_count,
    }
    tabs = [
        {
            "key": key,
            "label": SEMANTIC_LAYER_LIST_TAB_LABELS[key],
            "count": tab_counts[key],
            "active": key == active_tab,
        }
        for key in SEMANTIC_LAYER_LIST_TABS
    ]

    return {
        "models": models,
        "active_tab": active_tab,
        "tabs": tabs,
        "metric_rows": metric_rows,
        "page_facets": page_facets,
        "glossary_terms": glossary_terms,
        "metric_count": len(visible_metrics),
        "glossary_count": glossary_count,
        "glossary_count_label": glossary_count_label(glossary_count),
        "can_author_model": can_author_semantic_model(user, conn),
        "source_ref_filter": source_ref_filter,
        "source_ref_name": source_ref_name,
    }


class SemanticLayerModelCounts(BaseModel):
    datasets: int = 0
    metrics: int = 0
    constraints: int = 0
    relationships: int = 0
    glossary: int = 0


class SemanticLayerModel(BaseModel):
    id: str | None = None
    slug: str
    name: str
    description: str | None = None
    dialects: list[str]
    source: str | None = None
    source_label: str | None = None
    is_imported: bool
    status: str | None = None
    validation_errors: list[str]
    counts: SemanticLayerModelCounts


def _description_markdown(metric: dict, is_html: bool) -> str | None:
    if not is_html:
        return _optional_text(metric.get("description"))
    html = metric.get("description_html") or ""
    if not html:
        return None
    from markdownify import markdownify

    return markdownify(str(html), heading_style="ATX").strip() or None


class SemanticLayerMetric(BaseModel):
    id: str
    name: str
    display_name: str | None = None
    description: str | None = None
    description_text: str
    description_is_html: bool
    description_markdown: str | None = None
    type: str | None = None
    unit: str | None = None
    grain: str | None = None
    table_name: str | None = None
    tables: list[str]
    dimensions: list[str]
    synonyms: list[str]
    time_column: str | None = None
    expression: str | None = None
    sql: str
    sql_variants: dict[str, str]
    filters: list[str]
    notes: list[str]
    validation: str | None = None
    source: str
    model_href: str | None = None
    catalog_href: str | None = None
    defined_in_label: str
    facet_model: str
    facet_domain: str
    facet_source: str


class SemanticLayerSeeAlso(BaseModel):
    label: str
    kind: str


class SemanticLayerGlossaryTerm(BaseModel):
    id: str
    term: str
    definition: str
    definition_text: str
    source: str
    see_also: list[SemanticLayerSeeAlso]
    defined_in_label: str
    facet_model: str
    facet_source: str


class SemanticLayerTab(BaseModel):
    key: str
    label: str
    count: int


class SemanticLayerFacetOption(BaseModel):
    value: str
    label: str
    count: int


class SemanticLayerFacet(BaseModel):
    key: str
    label: str
    options: list[SemanticLayerFacetOption]


class SemanticLayerSourceFilter(BaseModel):
    ref: str
    name: str


class SemanticLayerList(BaseModel):
    tabs: list[SemanticLayerTab]
    models: list[SemanticLayerModel]
    metrics: list[SemanticLayerMetric]
    glossary: list[SemanticLayerGlossaryTerm]
    glossary_count_label: str
    facets: list[SemanticLayerFacet]
    can_author_model: bool
    metric_governance: bool
    source_filter: SemanticLayerSourceFilter | None = None


def _str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [str(v) for v in value if v is not None and str(v) != ""]


def _optional_text(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    return str(value)


def build_semantic_layer_list(
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    *,
    source_ref: str | None = None,
) -> SemanticLayerList:
    from app.api.metrics import stores_html

    ctx = build_semantic_layer_context(user, conn, source_ref=source_ref)
    source_filter = (
        SemanticLayerSourceFilter(ref=ctx["source_ref_filter"], name=ctx["source_ref_name"] or ctx["source_ref_filter"])
        if ctx["source_ref_filter"]
        else None
    )
    return SemanticLayerList(
        tabs=[SemanticLayerTab(key=t["key"], label=t["label"], count=t["count"]) for t in ctx["tabs"]],
        models=[
            SemanticLayerModel(
                id=_optional_text(m["id"]),
                slug=m["slug"],
                name=str(m["name"]),
                description=_optional_text(m["description"]),
                dialects=_str_list(m["dialects"]),
                source=_optional_text(m["source"]),
                source_label=_optional_text(m["source_label"]),
                is_imported=bool(m["is_imported"]),
                status=_optional_text(m["status"]),
                validation_errors=_str_list(m["validation_errors"]),
                counts=SemanticLayerModelCounts(**(m["counts"] or {})),
            )
            for m in ctx["models"]
        ],
        metrics=[
            SemanticLayerMetric(
                id=str(m.get("id")),
                name=str(m.get("name") or ""),
                display_name=_optional_text(m.get("display_name")),
                description=_optional_text(m.get("description")),
                description_text=m["description_text"] or "",
                description_is_html=bool(stores_html(m)),
                description_markdown=_description_markdown(m, bool(stores_html(m))),
                type=_optional_text(m.get("type")),
                unit=_optional_text(m.get("unit")),
                grain=_optional_text(m.get("grain")),
                table_name=_optional_text(m.get("table_name")),
                tables=_str_list(m.get("tables")),
                dimensions=_str_list(m.get("dimensions")),
                synonyms=_str_list(m.get("synonyms")),
                time_column=_optional_text(m.get("time_column")),
                expression=_optional_text(m.get("expression")),
                sql=str(m.get("sql") or ""),
                sql_variants={str(k): str(v) for k, v in m["sql_variants"].items()},
                filters=_str_list(m.get("filters")),
                notes=_str_list(m.get("notes")),
                validation=_optional_text(m.get("validation")),
                source=m["facet_source"],
                model_href=m.get("model_href"),
                catalog_href=m["catalog_href"],
                defined_in_label=m["defined_in_label"],
                facet_model=m["facet_model"],
                facet_domain=m["facet_domain"],
                facet_source=m["facet_source"],
            )
            for m in ctx["metric_rows"]
        ],
        glossary=[
            SemanticLayerGlossaryTerm(
                id=str(t.get("id")),
                term=str(t.get("term") or ""),
                definition=str(t.get("definition") or ""),
                definition_text=t["definition_text"] or "",
                source=t["facet_source"],
                see_also=[SemanticLayerSeeAlso(**r) for r in t["see_also_refs"]],
                defined_in_label=t["defined_in_label"],
                facet_model=t["facet_model"],
                facet_source=t["facet_source"],
            )
            for t in ctx["glossary_terms"]
        ],
        glossary_count_label=ctx["glossary_count_label"],
        facets=[
            SemanticLayerFacet(
                key=key,
                label=label,
                options=[SemanticLayerFacetOption(value=v, label=str(lbl), count=n) for v, lbl, n in opts],
            )
            for key, label, opts in ctx["page_facets"]
        ],
        can_author_model=ctx["can_author_model"],
        metric_governance=get_metric_governance_enabled(),
        source_filter=source_filter,
    )
