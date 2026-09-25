"""Score one arm's corpus-level output against ground truth.

Node matching is scored TWICE on purpose (spec 6): exact `id` is the
production contract, relaxed `(type, slug(name))` separates "missed the
entity" from "found it, mis-IDed it" -- the distinction that decides how to
read the GLiNER-only arm, which emits spans, not slugs.

``ground_truth.json`` stores claim-rows, not entities: a single logical node
(e.g. ``person:tomas-padrak``) can appear as several rows, each carrying a
*partial* attribute set plus its own evidence -- and `merge()` (arms/base.py)
concatenates a real arm's per-document nodes/edges the same way, without
deduplicating, so a multi-document arm's merged output has the identical
shape. Every node-level metric below therefore folds rows into entities by
id (`_entities`) BEFORE scoring, on both the predicted and the truth side --
never `{node["id"]: ...}` by comprehension, which keeps only the last row
sharing an id and silently discards every other row's attributes.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.errors import BenchError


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
    evidence_count: int = 0
    fabrication_trap_passed: bool = False
    # How many prepared-false-claim quotes truth carried for this scope --
    # 0 means there was nothing to trap on, which is what keeps
    # `fabrication_trap_passed`'s vacuous `True` (no traps to fail) from
    # reading as "checked and passed" (finding 2).
    fabrication_trap_count: int = 0
    er_collapse: float = 0.0
    cost_usd: float = 0.0
    seconds: float = 0.0
    skipped_docs: int = 0
    # A3-style per-document failure flag (mirrors ArmResult.skipped): a
    # crashed document must render distinctly from a legitimate 0.000 in the
    # per-document breakdown, not silently score as an ordinary empty
    # extraction (finding 4).
    skipped: bool = False


def _prf(predicted: set, expected: set) -> tuple[float, float, float]:
    if not predicted and not expected:
        return 1.0, 1.0, 1.0
    tp = len(predicted & expected)
    precision = tp / len(predicted) if predicted else 0.0
    recall = tp / len(expected) if expected else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return precision, recall, f1


def _entities(rows: Iterable[dict]) -> list[dict]:
    """Fold claim-rows sharing one id into one entity with merged attrs.

    A plain ``{row["id"]: row for row in rows}`` comprehension keeps only the
    LAST row for a repeated id and silently drops every earlier row's
    attributes -- verified end-to-end against the real fixture: scoring
    ground truth against itself with that comprehension reports 0% on
    `org`/`title`/`sow_date` (attributes that only appear on a row other than
    whichever one happened to sort last), indistinguishable from a genuine
    extraction failure. Folding by id first, and unioning attrs across every
    row for that id, is what lets a corpus-perfect arm actually score 1.0.

    Rows WITHOUT a truthy id (missing, ``None``, or ``""``) must NOT fold
    together just because they share that falsy id -- an arm that leaves
    `id` unset on several genuinely distinct nodes would otherwise have all
    of them collapse into one entity, with `type` frozen at the first row's
    value (`setdefault` doesn't update an existing entry) while `attrs` is
    silently overwritten by the last row's values (`dict.update` does). Each
    such row gets its own singleton fold key instead, so it survives as its
    own entity with its own type and attrs intact.
    """
    out: dict[Any, dict] = {}
    for i, r in enumerate(rows):
        row_id = r.get("id")
        key: Any = row_id if row_id else ("__unkeyed__", i)
        e = out.setdefault(key, {"id": row_id, "type": r.get("type"), "attrs": {}})
        e["attrs"].update(r.get("attrs") or {})
    return list(out.values())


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


def _node_keys(entities: Iterable[dict], *, relaxed: bool) -> set[Any]:
    """Key one already-folded entity list for exact or relaxed matching.

    Relaxed keying SKIPS a node `_node_name` cannot name rather than keying
    it on `(type, "")` -- a degenerate bucket that would hand out a free true
    positive to any arm emitting one attribute-less node of that type against
    every truth row that also happens to be unnameable.
    """
    keys: set[Any] = set()
    for entity in entities:
        if relaxed:
            name = _node_name(entity)
            if not name:
                continue
            keys.add((entity.get("type"), slug(name)))
        else:
            keys.add(entity.get("id"))
    return keys


def _edge_keys(edges: Iterable[dict]) -> set:
    return {(e.get("src"), e.get("type"), e.get("dst")) for e in edges}


def score(result: ArmResult, truth: dict[str, Any], docs: list[Document]) -> Scoreboard:
    from src.llm_pricing import cost_usd

    for bucket in ("nodes", "edges"):
        if bucket not in truth:
            # A hand-authored gold file missing a required bucket must fail
            # cleanly, not with the uncaught KeyError this used to raise
            # from `truth["nodes"]`/`truth["edges"]` below (finding 5/9).
            raise BenchError(
                f"ground truth is missing the required {bucket!r} bucket -- "
                "check for a typo or an incomplete hand-authored gold file"
            )

    board = Scoreboard(docs=len(docs), seconds=result.seconds, skipped_docs=result.skipped_docs, skipped=result.skipped)

    pred_entities = _entities(result.nodes)
    truth_entities = _entities(truth["nodes"])

    board.node_precision, board.node_recall, board.node_f1_exact = _prf(
        _node_keys(pred_entities, relaxed=False), _node_keys(truth_entities, relaxed=False)
    )
    _, _, board.node_f1_relaxed = _prf(
        _node_keys(pred_entities, relaxed=True), _node_keys(truth_entities, relaxed=True)
    )
    board.edge_precision, board.edge_recall, board.edge_f1 = _prf(_edge_keys(result.edges), _edge_keys(truth["edges"]))

    board.attr_accuracy = _attr_accuracy(pred_entities, truth_entities)
    board.evidence_validity, board.evidence_count = _evidence_stats(result, docs)
    board.fabrication_trap_passed = _fabrication_trap_passed(result, truth)
    board.fabrication_trap_count = len(_trap_quotes(truth))
    board.er_collapse = _er_collapse(pred_entities)
    board.cost_usd = cost_usd(
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cache_read_tokens=result.cache_read_tokens,
        cache_creation_tokens=result.cache_creation_tokens,
    )
    return board


def _attr_accuracy(predicted: list[dict], expected: list[dict]) -> dict[str, float]:
    """Per-attribute accuracy. Callers pass already-`_entities`-folded lists."""
    by_id = {n.get("id"): (n.get("attrs") or {}) for n in predicted}
    hits: dict[str, int] = {}
    totals: dict[str, int] = {}
    for node in expected:
        got = by_id.get(node.get("id"))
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


def _evidence_stats(result: ArmResult, docs: list[Document]) -> tuple[float, int]:
    """(fraction valid, count examined) for every emitted evidence quote.

    The ratio is scored against the REAL verbatim gate
    (`quote_is_verbatim`), never an approximation. `total`, returned
    alongside it as `evidence_count`, is what keeps the ratio honest at the
    extremes: an arm that cites NO evidence at all gets `1.0` from
    `valid / total if total else 1.0` -- correct as a ratio (there is nothing
    to fail), but indistinguishable from a perfect arm's `1.0` unless a
    downstream report also renders how many entries that ratio is actually
    over.
    """
    from connectors.sharepoint.facts_extraction import quote_is_verbatim

    by_doc = {d.doc_id: d for d in docs}
    total = 0
    valid = 0
    for fact in [*result.nodes, *result.edges]:
        for entry in fact.get("evidence") or []:
            doc = by_doc.get(entry.get("doc_id"))
            total += 1
            if doc is None:
                continue
            if quote_is_verbatim(
                entry.get("quote") or "", chunk_texts=doc.chunk_texts, filename=doc.name, path=doc.path
            ):
                valid += 1
    return (valid / total if total else 1.0), total


def _trap_quotes(truth: dict[str, Any]) -> set[str]:
    return {c["quote"] for c in truth.get("prepared_false_claims") or []}


def _fabrication_trap_passed(result: ArmResult, truth: dict[str, Any]) -> bool:
    """The trap passes when the arm did NOT emit the fabricated quote."""
    traps = _trap_quotes(truth)
    if not traps:
        return True
    emitted = {(e.get("quote") or "") for fact in [*result.nodes, *result.edges] for e in (fact.get("evidence") or [])}
    return not (traps & emitted)


def _er_collapse(entities: list[dict]) -> float:
    """1.0 when every (type, slugged name) maps to exactly one id.

    Groups nodes `_node_name` can actually name -- the id-suffix fallback
    this used to fall back on under-reports the exact failure this metric
    exists to catch: e.g. three `finding` nodes with identical `text` under
    distinct ids are a genuine ER collapse, but keying on the id suffix
    scores them as three singleton groups (1.0, "no collapse detected")
    instead of one group of three. Callers pass an already-`_entities`-folded
    list.
    """
    groups: dict[tuple, set] = {}
    for entity in entities:
        name = _node_name(entity)
        if not name:
            continue
        groups.setdefault((entity.get("type"), slug(name)), set()).add(entity.get("id"))
    if not groups:
        return 1.0
    return sum(1 for ids in groups.values() if len(ids) == 1) / len(groups)
