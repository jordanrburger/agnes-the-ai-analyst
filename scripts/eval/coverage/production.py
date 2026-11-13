from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from scripts.eval.coverage.estimators import PhaseTwoDoc
from scripts.eval.coverage.label import MENTION_ONLY, STATED_RELATION_PREFIX, extraction_rows, stated_facts
from scripts.eval.coverage.units import graph_ids
from scripts.eval.extraction_score import (
    VALUE_PREFIX,
    Emitted,
    _documents,
    _forms,
    _index,
    _matches,
    emitted_facts,
    normalise_text,
)


def _located(fact: Mapping[str, Any], items: Sequence[Emitted]) -> bool:
    index = _index(items)
    docs = _documents(fact)
    return any(items[i].doc in docs for i in index.candidates(fact) if _matches(fact, items[i]))


def _facts(doc: str, labels: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [fact for fact in stated_facts(doc, labels) if not fact.get(MENTION_ONLY)]


def phase_two_doc(
    stratum: str,
    doc: str,
    first: Mapping[str, Any],
    second: Mapping[str, Any] | None,
    graph_rows: Sequence[Mapping[str, Any]],
) -> PhaseTwoDoc:
    graph = emitted_facts(graph_rows)
    first_facts = _facts(doc, first)
    first_found = [_located(fact, graph) for fact in first_facts]
    a_found = float(sum(first_found))
    a_missed = float(len(first_facts) - sum(first_found))
    if second is None:
        return PhaseTwoDoc(stratum, a_found, a_missed, None)
    first_items = emitted_facts([extraction_rows(doc, first)])
    second_items = emitted_facts([extraction_rows(doc, second)])
    cells = {"found": [0.0, 0.0, 0.0], "missed": [0.0, 0.0, 0.0]}
    for fact in _facts(doc, second):
        cell = "found" if _located(fact, graph) else "missed"
        cells[cell][0 if _located(fact, first_items) else 2] += 1
    for fact, found in zip(first_facts, first_found, strict=True):
        if not _located(fact, second_items):
            cells["found" if found else "missed"][1] += 1
    return PhaseTwoDoc(stratum, a_found, a_missed, {cell: (v[0], v[1], v[2]) for cell, v in cells.items()})


def unify_entities(facts: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    parent: dict[str, str] = {}

    def root(entity: str) -> str:
        while parent.get(entity, entity) != entity:
            parent[entity] = parent.get(parent[entity], parent[entity])
            entity = parent[entity]
        return entity

    owner: dict[tuple[str, str], str] = {}
    names: dict[str, set[str]] = defaultdict(set)
    for fact in facts:
        for side in ("subject", "object"):
            entity = str(fact[side])
            if entity.startswith(VALUE_PREFIX):
                continue
            names[entity].update(str(alias) for alias in fact.get(f"{side}_aliases") or [])
            for form in _forms(fact, side):
                key = (entity.split(":", 1)[0], form)
                if key in owner:
                    a, b = root(owner[key]), root(entity)
                    if a != b:
                        parent[max(a, b)] = min(a, b)
                else:
                    owner[key] = entity
    merged: dict[str, set[str]] = defaultdict(set)
    for entity, aliases in names.items():
        merged[root(entity)].update(aliases)
    out = []
    for fact in facts:
        row = dict(fact)
        for side in ("subject", "object"):
            entity = str(fact[side])
            if entity.startswith(VALUE_PREFIX):
                continue
            row[side] = root(entity)
            row[f"{side}_aliases"] = sorted(merged[root(entity)] | set(fact.get(f"{side}_aliases") or []))
        out.append(row)
    return out


def _tokens(slug: str) -> frozenset[str]:
    return frozenset(part for part in slug.split("-") if part)


def link_to_graph(facts: Sequence[dict[str, Any]], extracted: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    by_doc: dict[str, dict[tuple[str, frozenset[str]], set[str]]] = defaultdict(lambda: defaultdict(set))
    for row in extracted:
        for gid in graph_ids(row):
            kind, _, slug = gid.partition(":")
            by_doc[str(row.get("doc_id"))][(kind, _tokens(slug))].add(slug)
    out = []
    for fact in facts:
        row = dict(fact)
        for side in ("subject", "object"):
            entity = str(fact[side])
            if entity.startswith(VALUE_PREFIX):
                continue
            kind = entity.split(":", 1)[0]
            found = {
                slug
                for doc in _documents(fact)
                for form in _forms(fact, side)
                for slug in by_doc.get(doc, {}).get((kind, _tokens(form)), ())
            }
            extra = sorted(found - _forms(fact, side))
            if extra:
                row[f"{side}_aliases"] = [*(fact.get(f"{side}_aliases") or []), *extra]
        out.append(row)
    return out


def label_facts(
    labels: Mapping[str, Mapping[str, Any]], extracted: Sequence[Mapping[str, Any]] | None = None
) -> list[dict[str, Any]]:
    facts = [fact for doc in sorted(labels) for fact in stated_facts(doc, labels[doc])]
    return unify_entities(link_to_graph(facts, extracted) if extracted is not None else facts)


def in_truth_scope(
    stated: Sequence[dict[str, Any]], labels: Mapping[str, Mapping[str, Any]], truth: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    truth_by_doc: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for fact in truth:
        for doc in _documents(fact):
            truth_by_doc[doc].append(fact)
    keep: set[tuple[str, str]] = set()
    for doc, body in labels.items():
        for position, fact in enumerate(body.get("facts") or []):
            for item in emitted_facts([extraction_rows(doc, {"facts": [fact]})]):
                if any(_matches(known, item) for known in truth_by_doc.get(doc, ())):
                    part = "" if item.kind == "edge" else item.name.partition(".")[2]
                    keep.add((f"label|{doc}|{position}", part))
    return [fact for fact in stated if _statement_key(fact) in keep]


def _statement_key(fact: Mapping[str, Any]) -> tuple[str, str]:
    base = "|".join(str(fact["id"]).split("|")[:3])
    if str(fact["relation"]).startswith(STATED_RELATION_PREFIX):
        return base, ""
    return base, str(fact.get("label_relation") or fact["relation"])


def _names_fact(text: str, fact: Mapping[str, Any]) -> bool:
    values = fact.get("value_forms") or [fact.get("object_name")]
    names = fact.get("subject_aliases") or [fact.get("subject_name")]
    return any(normalise_text(str(v)) in text for v in values if v) and any(
        normalise_text(str(n)) in text for n in names if n
    )


def gaps_in_truth_scope(labels: Mapping[str, Mapping[str, Any]], truth: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    truth_by_doc: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for fact in truth:
        for doc in _documents(fact):
            truth_by_doc[doc].append(fact)
    out: dict[str, int] = {}
    for doc, body in labels.items():
        entries = [normalise_text(str(entry)) for entry in body.get("unrepresentable") or []]
        out[doc] = sum(any(_names_fact(text, fact) for fact in truth_by_doc.get(doc, ())) for text in entries)
    return out
