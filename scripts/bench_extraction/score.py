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
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.errors import BenchError

_IDENTITY_ATTRS = frozenset({"name", "text", "title"})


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
    er_under_merge: float = 0.0
    er_over_merge: float = 0.0
    er_purity: float | None = None
    er_conflict_rate_per_1000_docs: float | None = None
    er_orphan_rate: float | None = None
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
        e = out.setdefault(key, {"id": row_id, "type": r.get("type"), "attrs": {}, "spellings": {}})
        attrs = r.get("attrs") or {}
        e["attrs"].update(attrs)
        for attr in _IDENTITY_ATTRS & attrs.keys():
            e["spellings"].setdefault(attr, []).append(attrs[attr])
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


def _node_keys(entities: Iterable[dict], *, relaxed: bool, name_aliases: dict[tuple, tuple] | None = None) -> set[Any]:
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
            key = (entity.get("type"), slug(name))
            keys.add((name_aliases or {}).get(key, key))
        else:
            keys.add(entity.get("id"))
    return keys


def _edge_keys(edges: Iterable[dict]) -> set:
    return {(e.get("src"), e.get("type"), e.get("dst")) for e in edges}


def score(result: ArmResult, truth: dict[str, Any], docs: list[Document]) -> Scoreboard:
    from src.llm_pricing import aggregate_cost_usd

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

    merges = _trap_merges(truth)
    pred_nodes = _canonical_nodes(result.nodes, merges)
    truth_nodes = _canonical_nodes(truth["nodes"], merges)
    pred_entities = _entities(pred_nodes)
    truth_entities = _entities(truth_nodes)
    name_aliases = _name_aliases(truth["nodes"], merges)

    board.node_precision, board.node_recall, board.node_f1_exact = _prf(
        _node_keys(pred_entities, relaxed=False), _node_keys(truth_entities, relaxed=False)
    )
    _, _, board.node_f1_relaxed = _prf(
        _node_keys(pred_entities, relaxed=True, name_aliases=name_aliases),
        _node_keys(truth_entities, relaxed=True, name_aliases=name_aliases),
    )
    board.edge_precision, board.edge_recall, board.edge_f1 = _prf(
        _edge_keys(_canonical_edges(result.edges, merges)), _edge_keys(_canonical_edges(truth["edges"], merges))
    )

    board.attr_accuracy = _attr_accuracy(pred_entities, truth_entities)
    board.evidence_validity, board.evidence_count = _evidence_stats(result, docs)
    board.fabrication_trap_passed = _fabrication_trap_passed(result, truth)
    board.fabrication_trap_count = len(_trap_quotes(truth))
    resolution = _entity_resolution(result, truth, len(docs))
    board.er_under_merge = resolution.under_merge
    board.er_over_merge = resolution.over_merge
    board.er_collapse = resolution.score
    board.er_purity = resolution.purity
    board.er_conflict_rate_per_1000_docs = resolution.conflict_rate_per_1000_docs
    board.er_orphan_rate = resolution.orphan_rate
    board.cost_usd = aggregate_cost_usd(
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cache_read_tokens=result.cache_read_tokens,
        cache_creation_tokens=result.cache_creation_tokens,
    )
    return board


def _attr_accuracy(predicted: list[dict], expected: list[dict]) -> dict[str, float]:
    """Per-attribute accuracy. Callers pass already-`_entities`-folded lists."""
    by_id = {n.get("id"): n for n in predicted}
    hits: dict[str, int] = {}
    totals: dict[str, int] = {}
    for node in expected:
        got = by_id.get(node.get("id"))
        for attr, want in (node.get("attrs") or {}).items():
            totals[attr] = totals.get(attr, 0) + 1
            if got is not None and any(_attr_equal(v, want) for v in _candidate_values(got, attr)):
                hits[attr] = hits.get(attr, 0) + 1
    return {a: hits.get(a, 0) / totals[a] for a in sorted(totals)}


def _candidate_values(entity: dict, attr: str) -> list[Any]:
    spellings = (entity.get("spellings") or {}).get(attr)
    return list(spellings) if spellings else [(entity.get("attrs") or {}).get(attr)]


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


def _trap_merges(truth: dict[str, Any]) -> dict[str, str]:
    trap = ((truth.get("planted_elements") or {}).get("traps") or {}).get("entity_resolution")
    traps = trap if isinstance(trap, list) else [trap] if trap else []
    return {
        t["variant_id"]: t["canonical_id"]
        for t in traps
        if t.get("variant_id") and t.get("canonical_id") and t["variant_id"] != t["canonical_id"]
    }


def _canonical_nodes(rows: Iterable[dict], merges: dict[str, str]) -> list[dict]:
    ordered = sorted(rows, key=lambda r: r.get("id") not in merges)
    return [{**r, "id": merges[r["id"]]} if r.get("id") in merges else r for r in ordered]


def _canonical_edges(edges: Iterable[dict], merges: dict[str, str]) -> list[dict]:
    out = []
    for edge in edges:
        src, dst = merges.get(edge.get("src"), edge.get("src")), merges.get(edge.get("dst"), edge.get("dst"))
        if src == dst and edge.get("src") != edge.get("dst"):
            continue
        out.append({**edge, "src": src, "dst": dst})
    return out


def _name_aliases(truth_nodes: list[dict], merges: dict[str, str]) -> dict[tuple, tuple]:
    names: dict[str, tuple] = {}
    for row in truth_nodes:
        name = _node_name(row)
        if row.get("id") and name:
            names.setdefault(row["id"], (row.get("type"), slug(name)))
    return {names[v]: names[c] for v, c in merges.items() if v in names and c in names}


def _evidence_docs(row: dict) -> set[str]:
    return {e["doc_id"] for e in row.get("evidence") or [] if e.get("doc_id")}


def _slugs_overlap(a: str, b: str) -> bool:
    return f"-{a}-" in f"-{b}-" or f"-{b}-" in f"-{a}-"


@dataclass(frozen=True)
class _TruthIndex:
    ids: frozenset[str]
    by_name: dict[tuple, set[str]]
    docs: dict[str, set[str]]


def _truth_index(truth_nodes: list[dict]) -> _TruthIndex:
    by_name: dict[tuple, set[str]] = {}
    docs: dict[str, set[str]] = {}
    for row in truth_nodes:
        row_id = row.get("id")
        if not row_id:
            continue
        docs.setdefault(row_id, set()).update(_evidence_docs(row))
        name = _node_name(row)
        if name:
            by_name.setdefault((row.get("type"), slug(name)), set()).add(row_id)
    return _TruthIndex(ids=frozenset(docs), by_name=by_name, docs=docs)


def _resolve_truth_id(row: dict, index: _TruthIndex) -> str | None:
    row_id = row.get("id")
    merged_from = row.get("merged_from")
    name = slug(_node_name(row))
    if name:
        node_type = row.get("type")
        candidates = set(index.by_name.get((node_type, name), ()))
        if not candidates:
            for (candidate_type, candidate_slug), ids in index.by_name.items():
                if candidate_type == node_type and _slugs_overlap(candidate_slug, name):
                    candidates |= ids
        row_docs = _evidence_docs(row)
        supported = {c for c in candidates if index.docs[c] & row_docs}
        if not supported and merged_from in index.ids and index.docs[merged_from] & row_docs:
            return merged_from
        pool = supported or candidates
        if len(pool) == 1:
            return next(iter(pool))
        if merged_from in pool:
            return merged_from
        if row_id in pool:
            return row_id
    if merged_from in index.ids:
        return merged_from
    return row_id if row_id in index.ids else None


def _conflicted_attrs(rows: list[dict]) -> dict[str, dict[str, bool]]:
    seen: dict[str, set[str]] = {}
    for row in rows:
        for attr, value in (row.get("attrs") or {}).items():
            if attr not in _IDENTITY_ATTRS:
                seen.setdefault(attr, set()).add(str(value).strip())
    return {attr: {"conflicted": True} for attr, values in seen.items() if len(values) > 1}


def _facts_with_trap_aliases(truth_nodes: list[dict], merges: dict[str, str]) -> list[dict]:
    from scripts.eval.metrics import expected_facts_from_manifest

    facts = expected_facts_from_manifest({"nodes": [n for n in truth_nodes if n.get("id") and n.get("type")]})
    by_key = {f["natural_key"]: f for f in facts}
    for variant, canonical in merges.items():
        if variant in by_key and canonical in by_key:
            by_key[canonical]["aliases"].append(variant)
            del by_key[variant]
    return list(by_key.values())


def _majority_aliases(truth_ids: list[str], merges: dict[str, str]) -> list[str]:
    votes = Counter(merges.get(t, t) for t in truth_ids)
    if not votes:
        return []
    winner = min(votes, key=lambda entity: (-votes[entity], entity))
    return sorted({t for t in truth_ids if merges.get(t, t) == winner})


@dataclass(frozen=True)
class EntityResolution:
    under_merge: float
    over_merge: float
    score: float
    purity: float | None
    conflict_rate_per_1000_docs: float | None
    orphan_rate: float | None


def _entity_resolution(result: ArmResult, truth: dict[str, Any], doc_count: int) -> EntityResolution:
    from scripts.eval.metrics import cluster_purity, conflict_rate_per_1000_docs, orphan_rate

    merges = _trap_merges(truth)
    index = _truth_index(truth["nodes"])

    clusters: dict[Any, list[dict]] = {}
    for position, row in enumerate(result.nodes):
        row_id = row.get("id")
        clusters.setdefault(row_id if row_id else ("__unkeyed__", position), []).append(row)
    row_truth_ids = {
        key: [t for t in (_resolve_truth_id(row, index) for row in rows) if t] for key, rows in clusters.items()
    }
    resolved = {key: set(ids) for key, ids in row_truth_ids.items()}

    traps_present = 0
    traps_unmerged = 0
    for variant, canonical in merges.items():
        has_variant = any(variant in ids for ids in resolved.values())
        has_canonical = any(canonical in ids for ids in resolved.values())
        if has_variant and has_canonical:
            traps_present += 1
            if not any(variant in ids and canonical in ids for ids in resolved.values()):
                traps_unmerged += 1
    under_merge = traps_unmerged / traps_present if traps_present else 0.0

    scored = [ids for ids in resolved.values() if ids]
    impure = [ids for ids in scored if len({merges.get(t, t) for t in ids}) > 1]
    over_merge = len(impure) / len(scored) if scored else 0.0

    subjects = [
        {"id": key, "aliases": _majority_aliases(row_truth_ids[key], merges), "attrs": _conflicted_attrs(rows)}
        for key, rows in clusters.items()
    ]
    edge_counts: dict[Any, int] = {}
    for edge in result.edges:
        for endpoint in {edge.get("src"), edge.get("dst")}:
            edge_counts[endpoint] = edge_counts.get(endpoint, 0) + 1
    keyed_ids = [key for key in clusters if not isinstance(key, tuple)]

    return EntityResolution(
        under_merge=under_merge,
        over_merge=over_merge,
        score=(1.0 - under_merge) * (1.0 - over_merge),
        purity=cluster_purity(_facts_with_trap_aliases(truth["nodes"], merges), subjects),
        conflict_rate_per_1000_docs=conflict_rate_per_1000_docs(subjects, doc_count),
        orphan_rate=orphan_rate(keyed_ids, edge_counts),
    )
