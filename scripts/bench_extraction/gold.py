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


def bootstrap(per_model: dict[str, list[dict]], *, docs: list[Document]) -> dict[str, Any]:
    """Merge each model's facts into candidates tagged with who proposed them."""
    return {
        "nodes": _merge_candidates(per_model, _node_key),
        "edges": _merge_candidates(per_model, _edge_key),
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
    """Fold newly bootstrapped candidates into an existing gold file WITHOUT
    disturbing anything already reviewed."""
    out: dict[str, Any] = {"nodes": [], "edges": []}
    for bucket, key_of in (("nodes", _node_key), ("edges", _edge_key)):
        by_key = {key_of(f): f for f in existing.get(bucket) or []}
        for fact in new.get(bucket) or []:
            k = key_of(fact)
            if k in by_key and by_key[k].get("_reviewed"):
                continue  # a reviewed fact is never re-proposed or overwritten
            by_key.setdefault(k, fact)
        out[bucket] = list(by_key.values())
    return out
