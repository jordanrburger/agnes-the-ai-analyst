from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from scripts.eval.coverage.estimators import PhaseTwoDoc
from scripts.eval.coverage.label import extraction_rows, stated_facts
from scripts.eval.extraction_score import VALUE_PREFIX, Emitted, _documents, _forms, _index, _matches, emitted_facts


def _located(fact: Mapping[str, Any], items: Sequence[Emitted]) -> bool:
    index = _index(items)
    docs = _documents(fact)
    return any(items[i].doc in docs for i in index.candidates(fact) if _matches(fact, items[i]))


def phase_two_doc(
    stratum: str,
    doc: str,
    first: Mapping[str, Any],
    second: Mapping[str, Any] | None,
    graph_rows: Sequence[Mapping[str, Any]],
) -> PhaseTwoDoc:
    graph = emitted_facts(graph_rows)
    first_facts = stated_facts(doc, first)
    first_found = [_located(fact, graph) for fact in first_facts]
    a_found = float(sum(first_found))
    a_missed = float(len(first_facts) - sum(first_found))
    if second is None:
        return PhaseTwoDoc(stratum, a_found, a_missed, None)
    first_items = emitted_facts([extraction_rows(doc, first)])
    second_items = emitted_facts([extraction_rows(doc, second)])
    cells = {"found": [0.0, 0.0, 0.0], "missed": [0.0, 0.0, 0.0]}
    for fact in stated_facts(doc, second):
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


def label_facts(labels: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    return unify_entities([fact for doc in sorted(labels) for fact in stated_facts(doc, labels[doc])])
