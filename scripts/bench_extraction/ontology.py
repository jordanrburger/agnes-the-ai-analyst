"""ONE ontology, TWO renderings, derived from ONE translated model.

If the LLM prompt and the GLiNER schema disagree, the arms are not being
asked the same question and the comparison is void (spec 5.1). That is why
`assert_renderings_agree` RAISES rather than warns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_NODE_SOURCE_PREFIX = "ontology_node_type:"


class OntologyMismatch(RuntimeError):
    """The two renderings do not cover the same types. Never recoverable."""


@dataclass(frozen=True)
class GlinerSchema:
    entities: dict[str, str] = field(default_factory=dict)
    relations: list[str] = field(default_factory=list)
    attrs: dict[str, list[str]] = field(default_factory=dict)
    endpoints: dict[str, tuple[str, str]] = field(default_factory=dict)


def load_model(path: Path) -> dict[str, Any]:
    """ontology.yaml -> the Ossie semantic model, via the REAL translator.

    `translate_ontology` returns a whole Ossie *document* as YAML text —
    ``{"version": ..., "semantic_model": [<the model>]}`` — because that
    document shape is what the semantic-layer API stores. Both renderings
    below (and the production `render_ontology`) operate on the single
    model inside that list, so it is unwrapped here once rather than at
    every call site.
    """
    from scripts.ontology.import_ontology import translate_ontology

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    model_text, _report = translate_ontology(raw)
    document = yaml.safe_load(model_text)
    return document["semantic_model"][0]


def _node_datasets(model: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        d
        for d in (model.get("datasets") or [])
        if isinstance(d, dict) and str(d.get("source") or "").startswith(_NODE_SOURCE_PREFIX)
    ]


def render_for_llm(model: dict[str, Any]) -> str:
    """The production renderer, unmodified."""
    from connectors.sharepoint.facts_extraction import render_ontology

    return render_ontology([{"model": model, "name": model.get("name") or "ontology"}])


def render_for_gliner(model: dict[str, Any]) -> GlinerSchema:
    entities: dict[str, str] = {}
    attrs: dict[str, list[str]] = {}
    for dataset in _node_datasets(model):
        name = str(dataset["name"])
        entities[name] = (dataset.get("description") or name).strip()
        attrs[name] = [str(f["name"]) for f in (dataset.get("fields") or []) if isinstance(f, dict) and f.get("name")]

    relations: list[str] = []
    endpoints: dict[str, tuple[str, str]] = {}
    for rel in model.get("relationships") or []:
        if not isinstance(rel, dict) or not rel.get("name"):
            continue
        name = str(rel["name"])
        relations.append(name)
        endpoints[name] = (str(rel.get("from") or "*"), str(rel.get("to") or "*"))

    return GlinerSchema(entities=entities, relations=relations, attrs=attrs, endpoints=endpoints)


def assert_renderings_agree(model: dict[str, Any], llm_text: str, schema: GlinerSchema) -> None:
    node_types = {str(d["name"]) for d in _node_datasets(model)}
    edge_types = {str(r["name"]) for r in (model.get("relationships") or []) if isinstance(r, dict) and r.get("name")}

    missing_entities = node_types - set(schema.entities)
    missing_relations = edge_types - set(schema.relations)
    missing_in_prompt = {t for t in node_types | edge_types if t not in llm_text}

    problems = []
    if missing_entities:
        problems.append(f"absent from the GLiNER entity schema: {sorted(missing_entities)}")
    if missing_relations:
        problems.append(f"absent from the GLiNER relation schema: {sorted(missing_relations)}")
    if missing_in_prompt:
        problems.append(f"absent from the LLM prompt rendering: {sorted(missing_in_prompt)}")
    if problems:
        raise OntologyMismatch(
            "the two ontology renderings disagree, so the arms would not be "
            "answering the same question: " + "; ".join(problems)
        )
