from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from src.facts.ontology_attrs import (
    LIST_KEY,
    VOCAB_REF_KEY,
    agnes_extension,
    attribute_vocabularies,
    count_off_vocabulary,
    field_type_label,
    format_attribute,
    vocabulary_line_prefixes,
)

NODE_TYPE_SOURCE = "ontology_node_type:"


def _attribute_line(name: Any, type_label: Any, spec: Dict[str, Any], description: Any, inlined: Set[str]) -> str:
    allowed = spec.get("enum")
    if isinstance(allowed, list) and allowed and spec.get(VOCAB_REF_KEY):
        inlined.add(str(spec[VOCAB_REF_KEY]))
    return "        - " + format_attribute(name, type_label, allowed, description, is_list=spec.get(LIST_KEY) is True)


def _attribute_lines(fields: Sequence[Any], inlined: Set[str]) -> List[str]:
    lines: List[str] = []
    for field in fields:
        if not isinstance(field, dict) or not field.get("name"):
            continue
        extension = agnes_extension(field)
        lines.append(
            _attribute_line(
                field["name"], field_type_label(field, extension), extension, field.get("description"), inlined
            )
        )
    return lines


def _edge_attribute_lines(rel: Dict[str, Any], inlined: Set[str]) -> List[str]:
    edge_attrs = agnes_extension(rel).get("edge_attrs")
    if not isinstance(edge_attrs, dict):
        return []
    lines: List[str] = []
    for name, spec in edge_attrs.items():
        spec = spec if isinstance(spec, dict) else {}
        lines.append(_attribute_line(name, spec.get("type"), spec, spec.get("description"), inlined))
    return lines


def render_ontology(models: Sequence[Dict[str, Any]], *, attribute_detail: bool = False) -> str:
    """The ontology as the prompt sees it: entity types with their
    attributes, relationship types with their endpoints, and any guidance
    the translation folded into ``ai_context``.

    Deliberately a rendering of the STORED document rather than a copy of
    the producer's ``ontology.yaml``: the document is the owner (see
    CLAUDE.md, "Semantic layer"), so an ontology edited in the builder
    changes the next extraction pass without a code change.
    """
    lines: List[str] = []
    for entry in models:
        model = entry["model"]
        inlined: Set[str] = set()
        lines.append(f"# ontology: {model.get('name') or entry.get('name') or 'ontology'}")
        lines.append("")
        lines.append("entity types:")
        for dataset in model.get("datasets") or []:
            if not isinstance(dataset, dict):
                continue
            if not str(dataset.get("source") or "").startswith("ontology_node_type:"):
                continue
            name = dataset.get("name")
            description = (dataset.get("description") or "").strip()
            lines.append(f"  - {name}" + (f": {description}" if description else ""))
            if attribute_detail:
                attr_lines = _attribute_lines(dataset.get("fields") or [], inlined)
                if attr_lines:
                    lines.append("      attrs:")
                    lines.extend(attr_lines)
                continue
            attrs = [f.get("name") for f in (dataset.get("fields") or []) if isinstance(f, dict) and f.get("name")]
            if attrs:
                lines.append(f"      attrs: {', '.join(str(a) for a in attrs)}")
        relationships = model.get("relationships") or []
        if relationships:
            lines.append("")
            lines.append("relationship types:")
            for rel in relationships:
                if not isinstance(rel, dict):
                    continue
                line = f"  - {rel.get('name')}: {rel.get('from', '?')} -> {rel.get('to', '?')}"
                context = rel.get("ai_context")
                note = str((context.get("instructions") if isinstance(context, dict) else context) or "").strip()
                if note:
                    line += f" — {note}"
                lines.append(line)
                if attribute_detail:
                    attr_lines = _edge_attribute_lines(rel, inlined)
                    if attr_lines:
                        lines.append("      attrs:")
                        lines.extend(attr_lines)
        instructions = ((model.get("ai_context") or {}) if isinstance(model.get("ai_context"), dict) else {}).get(
            "instructions"
        )
        if instructions:
            lines.append("")
            lines.append("conventions and rules:")
            skip = vocabulary_line_prefixes(sorted(inlined))
            for raw_line in str(instructions).splitlines():
                if skip and raw_line.startswith(skip):
                    continue
                lines.append(f"  {raw_line}")
        lines.append("")
    return "\n".join(lines).strip()


def ontology_vocabulary(models: Sequence[Dict[str, Any]]) -> Tuple[Set[str], Set[str]]:
    node_types: Set[str] = set()
    edge_types: Set[str] = set()
    for entry in models:
        model = entry.get("model") or {}
        for dataset in model.get("datasets") or []:
            if isinstance(dataset, dict) and str(dataset.get("source") or "").startswith(NODE_TYPE_SOURCE):
                node_types.add(str(dataset.get("name")))
        for rel in model.get("relationships") or []:
            if not isinstance(rel, dict) or not rel.get("name"):
                continue
            edge_types.add(str(rel["name"]))
            node_types.update(str(rel[end]) for end in ("from", "to") if rel.get(end))
    return node_types, edge_types


def vocabulary_for(report: Any, load_models: Callable[[], List[Dict[str, Any]]]) -> Tuple[Set[str], Set[str]]:
    cached = getattr(report, "ontology_vocabulary", None)
    if cached is None:
        cached = ontology_vocabulary(load_models())
        report.ontology_vocabulary = cached
    return cached


def _id_type(subject_id: Any) -> str:
    return str(subject_id or "").split(":", 1)[0]


def _spelling_key(name: str) -> str:
    return re.sub(r"[-_\s]+", "_", name).casefold()


def canonicalise_id_prefixes(result: Any, node_types: Set[str]) -> int:
    renamed: Dict[str, str] = {}
    for node in result.nodes:
        declared, node_id = node.get("type"), node.get("id")
        if not isinstance(declared, str) or not isinstance(node_id, str):
            continue
        prefix, sep, rest = node_id.partition(":")
        if not sep or declared not in node_types or prefix == declared or prefix in node_types:
            continue
        if _spelling_key(prefix) != _spelling_key(declared):
            continue
        node["id"] = f"{declared}:{rest}"
        renamed[node_id] = node["id"]
    if not renamed:
        return 0
    for edge in result.edges:
        for end in ("src", "dst"):
            endpoint = edge.get(end)
            if isinstance(endpoint, str) and endpoint in renamed:
                edge[end] = renamed[endpoint]
    canonical = set(renamed.values())
    result.nodes[:] = _merge_touching(result.nodes, canonical)
    result.edges[:] = _merge_touching(result.edges, canonical)
    return len(renamed)


def _touches(fact: Dict[str, Any], ids: Set[str]) -> bool:
    return any(isinstance(fact.get(key), str) and fact[key] in ids for key in ("id", "src", "dst"))


def _merged_pair(first: Dict[str, Any], other: Dict[str, Any]) -> Dict[str, Any]:
    from connectors.sharepoint.facts_quotes import merged_fact

    filled = []
    for fact in (first, other):
        fact = dict(fact)
        if not isinstance(fact.get("evidence"), list):
            fact["evidence"] = []
        if not isinstance(fact.get("attrs"), dict):
            fact["attrs"] = {}
        filled.append(fact)
    combined = merged_fact(filled[0], filled[1])
    for key in ("evidence", "attrs"):
        if key not in first and key not in other:
            combined.pop(key, None)
    return combined


def _merge_touching(facts: List[Dict[str, Any]], ids: Set[str]) -> List[Dict[str, Any]]:
    from connectors.sharepoint.facts_quotes import fact_identity

    merged: List[Dict[str, Any]] = []
    position: Dict[str, int] = {}
    for fact in facts:
        if not _touches(fact, ids):
            merged.append(fact)
            continue
        key = fact_identity(fact)
        if key in position:
            merged[position[key]] = _merged_pair(merged[position[key]], fact)
        else:
            position[key] = len(merged)
            merged.append(fact)
    return merged


def drop_off_ontology(result: Any, vocabulary: Tuple[Set[str], Set[str]]) -> int:
    node_types, edge_types = vocabulary
    if not node_types:
        return 0
    nodes = [n for n in result.nodes if n.get("type") in node_types and _id_type(n.get("id")) in node_types]
    edges = [
        e
        for e in result.edges
        if e.get("type") in edge_types and _id_type(e.get("src")) in node_types and _id_type(e.get("dst")) in node_types
    ]
    dropped = len(result.nodes) - len(nodes) + len(result.edges) - len(edges)
    result.nodes[:] = nodes
    result.edges[:] = edges
    return dropped


def _canonical_id_prefix_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("extraction_facts_canonical_id_prefix"))


def attribute_detail_on() -> bool:
    from connectors.sharepoint.facts_prompt import attribute_detail_enabled

    return attribute_detail_enabled()


class _GateReport:
    @staticmethod
    def start(report: Any, ontology_models: Optional[List[Dict[str, Any]]]) -> None:
        report.facts_dropped_off_ontology = 0
        report.facts_ids_canonicalised = 0
        armed = attribute_detail_on()
        report.facts_off_vocabulary = {} if armed else None
        report.attribute_vocabularies = (
            attribute_vocabularies(ontology_models) if armed and ontology_models is not None else None
        )

    @staticmethod
    def fold(report: Any, result: Any, load_models: Callable[[], List[Dict[str, Any]]]) -> None:
        vocabulary = vocabulary_for(report, load_models)
        if _canonical_id_prefix_on():
            report.facts_ids_canonicalised += canonicalise_id_prefixes(result, vocabulary[0])
        report.facts_dropped_off_ontology += drop_off_ontology(result, vocabulary)
        if report.facts_off_vocabulary is None:
            return
        if report.attribute_vocabularies is None:
            report.attribute_vocabularies = attribute_vocabularies(load_models())
        counts = count_off_vocabulary([*result.nodes, *result.edges], report.attribute_vocabularies)
        for key, count in counts.items():
            report.facts_off_vocabulary[key] = report.facts_off_vocabulary.get(key, 0) + count

    @staticmethod
    def render(report: Any) -> Dict[str, Any]:
        out: Dict[str, Any] = {"facts_dropped_off_ontology": report.facts_dropped_off_ontology}
        if report.facts_ids_canonicalised or _canonical_id_prefix_on():
            out["facts_ids_canonicalised"] = report.facts_ids_canonicalised
        if report.facts_off_vocabulary is not None:
            out["facts_off_vocabulary"] = dict(sorted(report.facts_off_vocabulary.items()))
        return out


gate_report = _GateReport()
