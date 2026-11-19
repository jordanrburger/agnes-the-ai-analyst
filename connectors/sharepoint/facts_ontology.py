from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

NODE_TYPE_SOURCE = "ontology_node_type:"


def render_ontology(models: Sequence[Dict[str, Any]]) -> str:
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
                note = (rel.get("ai_context") or "").strip()
                if note:
                    line += f" — {note}"
                lines.append(line)
        instructions = ((model.get("ai_context") or {}) if isinstance(model.get("ai_context"), dict) else {}).get(
            "instructions"
        )
        if instructions:
            lines.append("")
            lines.append("conventions and rules:")
            for raw_line in str(instructions).splitlines():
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


class _GateReport:
    @staticmethod
    def start(report: Any, ontology_models: Optional[List[Dict[str, Any]]]) -> None:
        report.facts_dropped_off_ontology = 0
        report.facts_ids_canonicalised = 0

    @staticmethod
    def fold(report: Any, result: Any, load_models: Callable[[], List[Dict[str, Any]]]) -> None:
        vocabulary = vocabulary_for(report, load_models)
        if _canonical_id_prefix_on():
            report.facts_ids_canonicalised += canonicalise_id_prefixes(result, vocabulary[0])
        report.facts_dropped_off_ontology += drop_off_ontology(result, vocabulary)

    @staticmethod
    def render(report: Any) -> Dict[str, Any]:
        out: Dict[str, Any] = {"facts_dropped_off_ontology": report.facts_dropped_off_ontology}
        if report.facts_ids_canonicalised or _canonical_id_prefix_on():
            out["facts_ids_canonicalised"] = report.facts_ids_canonicalised
        return out


gate_report = _GateReport()
