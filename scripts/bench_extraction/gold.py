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


def _attr_conflicts(attrs_by_model: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Which attributes two or more models proposed different values for.

    Returns ``{attr_name: {model_key: value}}``, restricted to attribute
    names where the proposing models did not all agree -- empty when every
    model that named an attribute agreed on its value.
    """
    conflicts: dict[str, dict[str, Any]] = {}
    names = {name for attrs in attrs_by_model.values() for name in attrs}
    for name in names:
        by_model = {model: attrs[name] for model, attrs in attrs_by_model.items() if name in attrs}
        distinct = {_comparable(v) for v in by_model.values()}
        if len(distinct) > 1:
            conflicts[name] = by_model
    return conflicts


def _comparable(value: Any) -> Any:
    """A hashable stand-in for an attribute value, for conflict comparison.

    Attribute values are almost always scalars, but nothing in the wire
    format forbids a list/dict -- falling back to `repr` keeps the conflict
    check from raising on those rather than silently skipping them.
    """
    try:
        hash(value)
        return value
    except TypeError:
        return repr(value)


def _merge_candidates(per_model: dict[str, list[dict]], key_of: Callable[[dict], _Key]) -> list[dict]:
    """Merge every model's facts sharing one identity key into one candidate.

    The FIRST model to touch a key (in sorted, i.e. alphabetical, model-key
    order) supplies the candidate's surviving top-level fields, including
    `attrs` -- an arbitrary but deterministic choice, unchanged from before.
    What changed: every model's attrs for that key are now also recorded,
    and where two models proposed genuinely different values for the SAME
    attribute, that disagreement is captured in `_attr_conflicts` instead of
    silently vanishing behind whichever model happened to sort first (a real
    hazard: for two models named e.g. `gliner25` and `haiku`, sorted order
    always makes `gliner25`'s value win, which has nothing to do with which
    value is correct). `_print_fact` (`__main__.py`) surfaces this to the
    reviewer, and the final sort below refuses to treat a conflicting fact
    as unanimous.

    This deliberately does NOT union attrs the way `score._entities` does.
    `_entities` folds claim-rows that each carry a genuinely PARTIAL,
    non-overlapping attribute set -- unioning there is safe because there is
    nothing to disagree about, only gaps to fill. Here, two models are
    independently proposing a value for the SAME attribute; blindly
    unioning (last-model-wins) would just relocate the "whoever sorts last
    wins" accident this fix exists to remove rather than resolve it. A
    human has to see the values side by side and decide, which is what
    `_attr_conflicts` is for.
    """
    merged: dict[_Key, dict] = {}
    attrs_by_model: dict[_Key, dict[str, dict]] = {}
    for model_key in sorted(per_model):
        for i, fact in enumerate(per_model[model_key]):
            k = key_of(fact)
            if _is_unkeyed(k):
                # An identity-less fact has nothing to match on, so it can
                # neither corroborate nor be corroborated. Give it a key
                # unique to (model, position) rather than letting every
                # id-less fact share the degenerate `("node", None)` and
                # collapse into one Frankenstein candidate carrying an
                # unearned multi-model `_agreement`. Same hazard `_fold_keys`
                # guards on the merge side and `score._entities` on the
                # scoring side.
                k = (*k, "__unkeyed__", model_key, i)
            # `evidence` gets its own fresh list (never the incoming fact's
            # own list object) so unioning further evidence below mutates
            # only the merged candidate, never the caller's input fact.
            entry = merged.setdefault(k, {**fact, "_agreement": [], "evidence": list(fact.get("evidence") or [])})
            if model_key not in entry["_agreement"]:
                entry["_agreement"].append(model_key)
            # Union evidence so a reviewer sees every quote offered for a fact.
            seen = {(e.get("doc_id"), e.get("quote")) for e in entry["evidence"]}
            for ev in fact.get("evidence") or []:
                if (ev.get("doc_id"), ev.get("quote")) not in seen:
                    entry["evidence"].append(ev)
                    seen.add((ev.get("doc_id"), ev.get("quote")))
            # FOLD this model's rows for the key the way score._entities does --
            # union, later row wins. A model may emit several partial claim rows
            # for one id; assigning here kept only its last, so an attribute
            # unique to a middle row reached neither the reviewer nor gold.
            attrs_by_model.setdefault(k, {}).setdefault(model_key, {}).update(fact.get("attrs") or {})

    for k, entry in merged.items():
        per_model_attrs = attrs_by_model.get(k) or {}
        conflicts = _attr_conflicts(per_model_attrs)
        if conflicts:
            entry["_attr_conflicts"] = conflicts
        # UNION the attribute NAMES across proposers. Keeping only the first
        # proposer's `attrs` silently dropped any attribute that just one
        # model supplied: it is absent from `attrs` (first-wins) and absent
        # from `_attr_conflicts` (no disagreement -- only one model offered
        # it), so it reached neither the reviewer nor gold.
        #
        # This is NOT the union the docstring above declines. That one is
        # about a CONTESTED attribute, where two models give the same name
        # different values and picking either is the alphabetical accident
        # this code exists to remove -- those stay first-wins and are
        # surfaced through `_attr_conflicts` for a human to settle. A name
        # only one model proposed is not contested; there is nothing to
        # settle and nothing to lose by carrying it.
        #
        # Built as a FRESH dict from each model's folded attrs, never by adding
        # to `entry["attrs"]`: that is the first proposer's own input dict (the
        # candidate is a shallow copy), so adding to it rewrote the caller's
        # prediction and credited a later model's value to the first model.
        # `per_model_attrs` is in sorted model order, so a contested name keeps
        # the first model's value, as documented above.
        attrs: dict[str, Any] = {}
        for model_attrs in per_model_attrs.values():
            for name, value in model_attrs.items():
                attrs.setdefault(name, value)
        if attrs or "attrs" in entry:
            entry["attrs"] = attrs

    return sorted(merged.values(), key=lambda f: (review_priority(f), str(f.get("id") or f.get("src"))))


def review_priority(fact: dict[str, Any]) -> int:
    """How many proposers a fact counts as, for review ordering.

    Fewest first: that is where review effort pays. A fact carrying an
    unresolved attribute conflict must never sort as if it were unanimous
    just because every model agreed on its IDENTITY -- it counts as a single
    proposer, the same band as a genuine one-model fact, regardless of its
    real `_agreement` length.

    Shared by `_merge_candidates` (which orders the bootstrap file) and
    `__main__._verify_interactive` (which orders what the human actually
    walks). Those two surfaces silently disagreed once; keeping the rule in
    one place is what stops that recurring.
    """
    if fact.get("_attr_conflicts"):
        return 1
    return len(fact.get("_agreement") or [])


def _is_unkeyed(key: _Key) -> bool:
    """True when a key carries no identity beyond its bucket tag.

    `key_of` returns e.g. `("node", None)` for a fact with no id, so EVERY
    such fact hashes alike. Callers that fold on identity must special-case
    these rather than letting them collapse together.
    """
    return not any(key[1:])


def _fold_keys(facts: list[dict[str, Any]], key_of: Callable[[dict], _Key]) -> dict[_Key, dict[str, Any]]:
    """Key facts by identity, giving every identity-less fact its own
    singleton key instead of the degenerate key `key_of` would otherwise
    hand out to ALL of them (e.g. every id-less node keys to
    `("node", None)`, silently collapsing several distinct hand-added facts
    into one on the next merge). Mirrors the same hazard
    `score._entities` already guards against on the scoring side.
    """
    out: dict[_Key, dict[str, Any]] = {}
    for i, fact in enumerate(facts):
        key = key_of(fact)
        if _is_unkeyed(key):
            # POSITIONAL, and deliberately so: with no identity to match on
            # there is nothing better to key by. The consequence is that an
            # unreviewed id-less fact can still be replaced by a different
            # id-less fact that happens to occupy the same index in the
            # newly bootstrapped list. Reviewed facts are frozen by
            # `merge_gold` and so are never at risk; the exposure is limited
            # to unreviewed id-less candidates, which is strictly better
            # than the shared degenerate key that collapsed all of them.
            key = (*key, "__unkeyed__", i)
        out[key] = fact
    return out


def merge_gold(existing: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Fold newly bootstrapped candidates into an existing gold file.

    A reviewed fact is frozen: kept exactly as it is, never re-proposed or
    overwritten by a later bootstrap. An unreviewed fact is refreshed by the
    freshly proposed one instead — its evidence and `_agreement` (which
    drives review ordering) must be able to reflect a later run's
    corroboration, or the ordering never improves as the corpus grows.

    Any top-level key besides `nodes`/`edges` (e.g. a hand-added
    `prepared_false_claims` fabrication trap) is carried through untouched —
    this is a REVIEW WORKSPACE file that also happens to be the eventual
    scoring truth, and a bootstrap merge must never destroy bookkeeping it
    doesn't itself own.
    """
    out: dict[str, Any] = dict(existing)
    for bucket, key_of in (("nodes", _node_key), ("edges", _edge_key)):
        merged = _fold_keys(existing.get(bucket) or [], key_of)
        for key, fact in _fold_keys(new.get(bucket) or [], key_of).items():
            if key in merged and merged[key].get("_reviewed"):
                continue  # reviewed facts are frozen
            merged[key] = fact  # new or unreviewed: the latest proposal wins
        out[bucket] = list(merged.values())
    return out


class GoldEvidenceRejected(ValueError):
    """An accepted fact carried a quote the production gate would refuse."""


def accept(fact: dict[str, Any], *, docs: list[Document]) -> dict[str, Any]:
    """Mark a fact reviewed, after checking every quote against the REAL gate.

    A gold set containing evidence production would reject makes every arm
    look like it fabricates citations. Cheap to prevent here, expensive to
    discover later.

    A fact with NO evidence at all must also be refused: the `for entry in
    ...` loop below is vacuous over an empty/absent list, so it used to mark
    such a fact reviewed for free. The ontology requires every edge to carry
    evidence, and an unevidenced fact would count toward recall while
    `evidence_validity` never looks at it either -- worst of all on the
    hand-added path, where the reviewer is entering exactly the facts the
    models MISSED, the most valuable part of a gold set.
    """
    from connectors.sharepoint.facts_extraction import quote_is_verbatim

    evidence = fact.get("evidence") or []
    if not evidence:
        raise GoldEvidenceRejected("fact carries no evidence; every accepted fact must cite at least one quote")

    by_id = {d.doc_id: d for d in docs}
    for entry in evidence:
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
    strip = ("_agreement", "_reviewed", "_attr_conflicts", "merged_from")
    return {
        bucket: [{k: v for k, v in f.items() if k not in strip} for f in gold.get(bucket) or []]
        for bucket in ("nodes", "edges")
    }
