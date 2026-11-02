from __future__ import annotations

from typing import Literal, cast

import duckdb
from pydantic import BaseModel

from app.web.semantic_layer_view import (
    OBJECT_TYPE_LABELS,
    OBJECT_TYPE_TAB,
    ai_groups,
    ai_instructions_and_examples,
    dataset_field_rows,
    find_object,
    is_imported,
    metric_expressions,
    model_of,
    source_label,
)


class SemanticObjectNotFound(Exception):
    pass


ObjectType = Literal["dataset", "metric", "relationship", "constraint", "glossary"]


def _text(value: object) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


class SemanticAiContext(BaseModel):
    instructions: str | None = None
    examples: list[str] = []
    keywords: list[str] = []
    synonyms: list[str] = []
    anti_keywords: list[str] = []
    hints: list[str] = []
    warnings: list[str] = []


class SemanticFieldRow(BaseModel):
    name: str
    datatype: str
    role: str
    description: str


class SemanticDatasetDetail(BaseModel):
    fields: list[SemanticFieldRow]
    source: str | None = None


class SemanticMetricExpression(BaseModel):
    dialect: str
    expression: str


class SemanticMetricDetail(BaseModel):
    expressions: list[SemanticMetricExpression]


class SemanticRelationshipDetail(BaseModel):
    from_name: str
    to_name: str
    from_linked: bool
    to_linked: bool
    from_columns: list[str]
    to_columns: list[str]


class SemanticConstraintDetail(BaseModel):
    severity: str
    constraint_type: str | None = None
    rule: str
    metrics: list[str]


class SemanticGlossaryDetail(BaseModel):
    definition: str
    see_also: list[str]


class SemanticObjectDetail(BaseModel):
    slug: str
    model_name: str
    is_imported: bool
    source_label: str
    source_ref: str | None = None
    sync_mode: str
    object_type: ObjectType
    object_type_label: str
    back_tab: str
    object_name: str
    description: str | None = None
    registry_href: str | None = None
    ai: SemanticAiContext | None = None
    dataset: SemanticDatasetDetail | None = None
    metric: SemanticMetricDetail | None = None
    relationship: SemanticRelationshipDetail | None = None
    constraint: SemanticConstraintDetail | None = None
    glossary: SemanticGlossaryDetail | None = None


def build_semantic_object_detail(
    slug: str,
    object_id: str,
    *,
    model_id: str,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
) -> SemanticObjectDetail:
    from app.web.route_helpers import readable_model_for_link, registry_href_for_metric

    row = readable_model_for_link(slug, model_id, user, conn)
    if row is None:
        raise SemanticObjectNotFound(f"Semantic model '{slug}' not found")

    raw_type, _, object_name = object_id.partition(":")
    if raw_type not in OBJECT_TYPE_LABELS or not object_name:
        raise SemanticObjectNotFound(f"Unknown semantic object '{object_id}'")
    object_type = cast(ObjectType, raw_type)

    model = model_of(row)
    obj = find_object(model, object_type, object_name)
    if obj is None:
        raise SemanticObjectNotFound(f"{object_type} '{object_name}' not found in '{slug}'")

    instructions, examples = (
        ai_instructions_and_examples(obj) if object_type in ("dataset", "metric", "relationship") else (None, [])
    )
    ai = (
        SemanticAiContext(instructions=instructions, examples=examples, **ai_groups(obj))
        if object_type in ("dataset", "metric", "relationship")
        else None
    )

    registry_href = None
    if object_type == "metric":
        registry_href = registry_href_for_metric(row, _text(obj.get("name")) or object_name, user, conn)

    dataset = metric = relationship = constraint = glossary = None
    if object_type == "dataset":
        dataset = SemanticDatasetDetail(
            fields=[SemanticFieldRow(**f) for f in dataset_field_rows(obj)],
            source=obj.get("source"),
        )
    elif object_type == "metric":
        metric = SemanticMetricDetail(expressions=[SemanticMetricExpression(**e) for e in metric_expressions(obj)])
    elif object_type == "relationship":
        datasets_by_name = {
            str(d.get("name")).casefold(): d
            for d in model.get("datasets") or []
            if isinstance(d, dict) and d.get("name")
        }
        from_name = str(obj.get("from") or "")
        to_name = str(obj.get("to") or "")
        relationship = SemanticRelationshipDetail(
            from_name=from_name,
            to_name=to_name,
            from_linked=from_name.casefold() in datasets_by_name,
            to_linked=to_name.casefold() in datasets_by_name,
            from_columns=[str(c) for c in (obj.get("from_columns") or [])],
            to_columns=[str(c) for c in (obj.get("to_columns") or [])],
        )
    elif object_type == "constraint":
        constraint = SemanticConstraintDetail(
            severity=str(obj.get("severity") or "warning"),
            constraint_type=_text(obj.get("constraint_type")),
            rule=str(obj.get("rule") or ""),
            metrics=[str(m) for m in (obj.get("metrics") or [])],
        )
    elif object_type == "glossary":
        glossary = SemanticGlossaryDetail(
            definition=str(obj.get("definition") or ""),
            see_also=[str(s) for s in (obj.get("see_also") or [])],
        )

    return SemanticObjectDetail(
        slug=slug,
        model_name=row.get("name") or model.get("name") or slug,
        is_imported=is_imported(row.get("source")),
        source_label=source_label(row.get("source")),
        source_ref=row.get("source_ref"),
        sync_mode=row.get("sync_mode") or "synced",
        object_type=object_type,
        object_type_label=OBJECT_TYPE_LABELS[object_type],
        back_tab=OBJECT_TYPE_TAB[object_type],
        object_name=_text(obj.get("name")) or _text(obj.get("term")) or object_name,
        description=_text(obj.get("description")),
        registry_href=registry_href,
        ai=ai,
        dataset=dataset,
        metric=metric,
        relationship=relationship,
        constraint=constraint,
        glossary=glossary,
    )
