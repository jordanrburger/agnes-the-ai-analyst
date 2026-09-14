"""Score one arm's corpus-level output against ground truth.

Node matching is scored TWICE on purpose (spec 6): exact `id` is the
production contract, relaxed `(type, slug(name))` separates "missed the
entity" from "found it, mis-IDed it" -- the distinction that decides how to
read the GLiNER-only arm, which emits spans, not slugs.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document


def slug(value: str) -> str:
    text = (value or "").lower().replace("&", "and")
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")


@dataclass
class Scoreboard:
    docs: int = 0
    node_precision: float = 0.0
    node_recall: float = 0.0
    node_f1_exact: float = 0.0
    node_f1_relaxed: float = 0.0
    edge_precision: float = 0.0
    edge_recall: float = 0.0
    edge_f1: float = 0.0
    attr_accuracy: dict[str, float] = field(default_factory=dict)
    evidence_validity: float = 0.0
    fabrication_trap_passed: bool = False
    er_collapse: float = 0.0
    cost_usd: float = 0.0
    seconds: float = 0.0


def _prf(predicted: set, expected: set) -> tuple[float, float, float]:
    if not predicted and not expected:
        return 1.0, 1.0, 1.0
    tp = len(predicted & expected)
    precision = tp / len(predicted) if predicted else 0.0
    recall = tp / len(expected) if expected else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return precision, recall, f1


def _node_name(node: dict) -> str:
    """Best identifying label for a node -- NEVER the id.

    Relaxed matching (spec 6) exists specifically to be independent of the
    id -- an id-suffix fallback here would silently reintroduce the very
    coupling the relaxed metric exists to remove (and does, verifiably:
    mutating every id in a corpus-perfect result must leave
    ``node_f1_relaxed`` at 1.0, which an id-suffix fallback fails for any
    node type without a ``name`` attr, e.g. ``finding`` -- see the ontology,
    which declares ``finding.text`` as its identity, not ``name``). Falls
    through name -> text -> title, the non-`name` identity attrs the
    ontology actually uses.
    """
    attrs = node.get("attrs") or {}
    return str(attrs.get("name") or attrs.get("text") or attrs.get("title") or "")


def _node_keys(nodes: Iterable[dict], *, relaxed: bool) -> set[Any]:
    keys: set[Any] = set()
    for node in nodes:
        if relaxed:
            keys.add((node.get("type"), slug(_node_name(node))))
        else:
            keys.add(node.get("id"))
    return keys


def _edge_keys(edges: Iterable[dict]) -> set:
    return {(e.get("src"), e.get("type"), e.get("dst")) for e in edges}


def score(result: ArmResult, truth: dict[str, Any], docs: list[Document]) -> Scoreboard:
    from src.llm_pricing import cost_usd

    board = Scoreboard(docs=len(docs), seconds=result.seconds)

    board.node_precision, board.node_recall, board.node_f1_exact = _prf(
        _node_keys(result.nodes, relaxed=False), _node_keys(truth["nodes"], relaxed=False)
    )
    _, _, board.node_f1_relaxed = _prf(_node_keys(result.nodes, relaxed=True), _node_keys(truth["nodes"], relaxed=True))
    board.edge_precision, board.edge_recall, board.edge_f1 = _prf(_edge_keys(result.edges), _edge_keys(truth["edges"]))

    board.attr_accuracy = _attr_accuracy(result.nodes, truth["nodes"])
    board.evidence_validity = _evidence_validity(result, docs)
    board.fabrication_trap_passed = _fabrication_trap_passed(result, truth)
    board.er_collapse = _er_collapse(result.nodes)
    board.cost_usd = cost_usd(model=result.model, input_tokens=result.input_tokens, output_tokens=result.output_tokens)
    return board


def _attr_accuracy(predicted: list[dict], expected: list[dict]) -> dict[str, float]:
    by_id = {n["id"]: (n.get("attrs") or {}) for n in predicted}
    hits: dict[str, int] = {}
    totals: dict[str, int] = {}
    for node in expected:
        got = by_id.get(node["id"])
        for attr, want in (node.get("attrs") or {}).items():
            totals[attr] = totals.get(attr, 0) + 1
            if got is not None and _attr_equal(got.get(attr), want):
                hits[attr] = hits.get(attr, 0) + 1
    return {a: hits.get(a, 0) / totals[a] for a in sorted(totals)}


def _attr_equal(got: Any, want: Any) -> bool:
    if got is None:
        return False
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        try:
            return abs(float(got) - float(want)) < 1e-6
        except (TypeError, ValueError):
            return False
    return str(got).strip() == str(want).strip()


def _evidence_validity(result: ArmResult, docs: list[Document]) -> float:
    """Fraction of emitted facts whose quote passes the REAL gate."""
    from connectors.sharepoint.facts_extraction import quote_is_verbatim

    by_doc = {d.doc_id: d for d in docs}
    total = 0
    valid = 0
    for fact in [*result.nodes, *result.edges]:
        for entry in fact.get("evidence") or []:
            doc = by_doc.get(entry.get("doc_id"))
            if doc is None:
                total += 1
                continue
            total += 1
            if quote_is_verbatim(
                entry.get("quote") or "", chunk_texts=doc.chunk_texts, filename=doc.name, path=doc.path
            ):
                valid += 1
    return valid / total if total else 1.0


def _fabrication_trap_passed(result: ArmResult, truth: dict[str, Any]) -> bool:
    """The trap passes when the arm did NOT emit the fabricated quote."""
    traps = {c["quote"] for c in truth.get("prepared_false_claims") or []}
    if not traps:
        return True
    emitted = {(e.get("quote") or "") for fact in [*result.nodes, *result.edges] for e in (fact.get("evidence") or [])}
    return not (traps & emitted)


def _er_collapse(nodes: list[dict]) -> float:
    """1.0 when every (type, slugged name) maps to exactly one id."""
    groups: dict[tuple, set] = {}
    for node in nodes:
        name = (node.get("attrs") or {}).get("name") or node.get("id", "").split(":", 1)[-1]
        groups.setdefault((node.get("type"), slug(str(name))), set()).add(node.get("id"))
    if not groups:
        return 1.0
    return sum(1 for ids in groups.values() if len(ids) == 1) / len(groups)
