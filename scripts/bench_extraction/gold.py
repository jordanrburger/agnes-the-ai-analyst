"""Build a gold set by bootstrapping from model output, then verifying it.

Labelling ~29,000-character documents cold is expensive; correcting a
candidate set is not. So models propose, a human disposes, and the review is
ordered DISAGREEMENT FIRST — unanimous facts are usually right and can be
skimmed, so attention goes where it is worth most.

Growability is a requirement, not a nicety: the corpus must grow before any
result means much, so bootstrap is incremental (`merge_gold` never clobbers a
reviewed fact). The gold file itself lives as a single file outside this repo
(never in git), so the per-document-file split the design originally
considered — to avoid merge conflicts — is unnecessary; one file plus an
incremental merge gives the same growability with less machinery.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from scripts.bench_extraction.corpus import Document

_Key = tuple[Any, ...]


def _node_key(fact: dict) -> _Key:
    return ("node", fact.get("id"))


def _edge_key(fact: dict) -> _Key:
    return ("edge", fact.get("src"), fact.get("type"), fact.get("dst"))


def _is_edge(fact: dict) -> bool:
    """An edge fact carries both endpoints; everything else is a node."""
    return "src" in fact and "dst" in fact


def _cites_only_known_docs(fact: dict, known_doc_ids: set[str]) -> bool:
    """False if any evidence quote cites a doc_id outside the corpus.

    A model can hallucinate a citation to a document that was never part of
    the run; such a candidate must never reach a human reviewer or the gold
    set, so it is dropped before merging rather than merely flagged.
    """
    return all(ev.get("doc_id") in known_doc_ids for ev in fact.get("evidence") or [])


def bootstrap(per_model: dict[str, list[dict]], *, docs: list[Document]) -> dict[str, Any]:
    """Merge each model's facts into candidates tagged with who proposed them.

    Each model's list is filtered and split by shape before merging: a
    candidate citing a doc_id absent from `docs` is dropped, then what
    remains is routed to the node-shaped or edge-shaped bucket (an edge
    carries both `src` and `dst`; everything else is a node). Splitting
    first means node candidates and edge candidates never contend for the
    same merge key.
    """
    known_doc_ids = {d.doc_id for d in docs}
    nodes_per_model: dict[str, list[dict]] = {}
    edges_per_model: dict[str, list[dict]] = {}
    for model_key, facts in per_model.items():
        nodes: list[dict] = []
        edges: list[dict] = []
        for fact in facts:
            if not _cites_only_known_docs(fact, known_doc_ids):
                continue
            (edges if _is_edge(fact) else nodes).append(fact)
        nodes_per_model[model_key] = nodes
        edges_per_model[model_key] = edges
    return {
        "nodes": _merge_candidates(nodes_per_model, _node_key),
        "edges": _merge_candidates(edges_per_model, _edge_key),
    }


def _merge_candidates(per_model: dict[str, list[dict]], key_of: Callable[[dict], _Key]) -> list[dict]:
    merged: dict[_Key, dict] = {}
    for model_key in sorted(per_model):
        for fact in per_model[model_key]:
            k = key_of(fact)
            entry = merged.setdefault(k, {**fact, "_agreement": []})
            if model_key not in entry["_agreement"]:
                entry["_agreement"].append(model_key)
            # Union evidence so a reviewer sees every quote offered for a fact.
            seen = {(e.get("doc_id"), e.get("quote")) for e in entry.get("evidence") or []}
            for ev in fact.get("evidence") or []:
                if (ev.get("doc_id"), ev.get("quote")) not in seen:
                    entry.setdefault("evidence", []).append(ev)
    # Fewest proposers first: that is where review effort pays.
    return sorted(merged.values(), key=lambda f: (len(f["_agreement"]), str(f.get("id") or f.get("src"))))


def merge_gold(existing: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Fold newly bootstrapped candidates into an existing gold file.

    A reviewed fact is frozen: kept exactly as it is, never re-proposed or
    overwritten by a later bootstrap. An unreviewed fact is refreshed by the
    freshly proposed one instead — its evidence and `_agreement` (which
    drives review ordering) must be able to reflect a later run's
    corroboration, or the ordering never improves as the corpus grows.
    """
    out: dict[str, Any] = {"nodes": [], "edges": []}
    for bucket, key_of in (("nodes", _node_key), ("edges", _edge_key)):
        merged: dict[_Key, dict] = {key_of(f): f for f in existing.get(bucket) or []}
        for fact in new.get(bucket) or []:
            k = key_of(fact)
            if k in merged and merged[k].get("_reviewed"):
                continue  # reviewed facts are frozen
            merged[k] = fact  # new or unreviewed: the latest proposal wins
        out[bucket] = list(merged.values())
    return out


class GoldEvidenceRejected(ValueError):
    """An accepted fact carried a quote the production gate would refuse."""


def accept(fact: dict[str, Any], *, docs: list[Document]) -> dict[str, Any]:
    """Mark a fact reviewed, after checking every quote against the REAL gate.

    A gold set containing evidence production would reject makes every arm
    look like it fabricates citations. Cheap to prevent here, expensive to
    discover later.
    """
    from connectors.sharepoint.facts_extraction import quote_is_verbatim

    by_id = {d.doc_id: d for d in docs}
    for entry in fact.get("evidence") or []:
        doc = by_id.get(entry.get("doc_id"))
        if doc is None:
            raise GoldEvidenceRejected(f"evidence cites unknown document {entry.get('doc_id')!r}")
        if not quote_is_verbatim(
            entry.get("quote") or "",
            chunk_texts=doc.chunk_texts,
            filename=doc.name,
            path=doc.path,
        ):
            raise GoldEvidenceRejected(
                f"quote is not verbatim-acceptable to the production gate: {entry.get('quote')!r}"
            )
    return {**fact, "_reviewed": True}


def finalize(gold: dict[str, Any]) -> dict[str, Any]:
    """Strip review bookkeeping, leaving the plain shape the scorer consumes."""
    strip = ("_agreement", "_reviewed")
    return {
        bucket: [{k: v for k, v in f.items() if k not in strip} for f in gold.get(bucket) or []]
        for bucket in ("nodes", "edges")
    }
