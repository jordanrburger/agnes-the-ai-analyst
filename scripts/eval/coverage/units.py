from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.eval.extraction_score import VALUE_PREFIX, _documents, _forms, _index, _matches, emitted_facts
from scripts.eval.coverage.label import MENTION_ONLY

RECALL_METRICS = ("fact", "attr", "edge", "entity", "entity_exists")
SPLIT_METRIC = "split"
GAP_METRIC = "ontology_gap"
COVERAGE_METRIC = "fact_coverage"
PASSING_METRIC = "passing_mention_coverage"
METRICS = (*RECALL_METRICS, SPLIT_METRIC)
LABEL_METRICS = (*METRICS, COVERAGE_METRIC, GAP_METRIC, PASSING_METRIC)

Readable = Callable[[str], bool]
ALIAS_MIN_HITS = 10
ALIAS_MIN_SHARE = 0.8


@dataclass(frozen=True)
class Unit:
    doc: str
    counts: Mapping[str, tuple[float, float]]

    def stated(self, metric: str) -> float:
        return self.counts.get(metric, (0.0, 0.0))[0]

    def found(self, metric: str) -> float:
        return self.counts.get(metric, (0.0, 0.0))[1]


def everyone(_: str) -> bool:
    return True


def entity_forms(facts: Iterable[Mapping[str, Any]]) -> dict[str, frozenset[str]]:
    forms: dict[str, set[str]] = defaultdict(set)
    for fact in facts:
        for side in ("subject", "object"):
            entity = str(fact[side])
            if not entity.startswith(VALUE_PREFIX):
                forms[entity] |= _forms(fact, side)
    return {entity: frozenset(names) for entity, names in forms.items()}


def graph_ids(row: Mapping[str, Any]) -> set[str]:
    return {
        str(entity_id)
        for entity_id in [
            *(node.get("id") for node in row.get("nodes") or []),
            *(edge.get(side) for edge in row.get("edges") or [] for side in ("src", "dst")),
        ]
        if entity_id
    }


def _by_slug(forms: Mapping[str, frozenset[str]]) -> dict[tuple[str, str], set[str]]:
    by_slug: dict[tuple[str, str], set[str]] = defaultdict(set)
    for entity, names in forms.items():
        for name in names:
            by_slug[(entity.split(":", 1)[0], name)].add(entity)
    return by_slug


def type_aliases(extracted: Iterable[Mapping[str, Any]], forms: Mapping[str, frozenset[str]]) -> dict[str, str]:
    known = {entity.split(":", 1)[0] for entity in forms}
    by_slug = _by_slug(forms)
    types_of_slug: dict[str, set[str]] = defaultdict(set)
    for kind, slug in by_slug:
        types_of_slug[slug].add(kind)
    hits: dict[str, Counter[str]] = defaultdict(Counter)
    for row in extracted:
        for gid in graph_ids(row):
            kind, _, slug = gid.partition(":")
            if kind not in known:
                for target in types_of_slug.get(slug, ()):
                    hits[kind][target] += 1
    out = {}
    for kind, counts in hits.items():
        target, top = counts.most_common(1)[0]
        if top >= ALIAS_MIN_HITS and top >= ALIAS_MIN_SHARE * sum(counts.values()):
            out[kind] = target
    return out


def graph_mentions(
    extracted: Iterable[Mapping[str, Any]],
    forms: Mapping[str, frozenset[str]],
    readable: Readable = everyone,
    aliases: Mapping[str, str] | None = None,
) -> dict[tuple[str, str], frozenset[str]]:
    rows = list(extracted)
    by_slug = _by_slug(forms)
    alias = type_aliases(rows, forms) if aliases is None else aliases
    out: dict[tuple[str, str], frozenset[str]] = {}
    for row in rows:
        doc = str(row.get("doc_id"))
        if not readable(doc):
            continue
        for gid in graph_ids(row):
            kind, _, slug = gid.partition(":")
            entities = by_slug.get((alias.get(kind, kind), slug))
            if entities:
                out[(doc, gid)] = frozenset(entities)
    return out


def mention_shares(mentions: Mapping[tuple[str, str], frozenset[str]]) -> list[tuple[str, str, str, float]]:
    per_entity: Counter[str] = Counter()
    per_node: dict[str, Counter[str]] = defaultdict(Counter)
    for (_, gid), entities in mentions.items():
        for entity in entities:
            per_entity[entity] += 1
            per_node[entity][gid] += 1
    return [
        (doc, gid, entity, per_node[entity][gid] / per_entity[entity])
        for (doc, gid), entities in mentions.items()
        if len(entities) == 1
        for entity in entities
    ]


def build_units(
    stated: Sequence[Mapping[str, Any]],
    extracted: Sequence[Mapping[str, Any]],
    documents: Iterable[str],
    readable: Readable = everyone,
    unrepresentable: Mapping[str, int] | None = None,
) -> dict[str, Unit]:
    visible_rows = [row for row in extracted if readable(str(row.get("doc_id")))]
    items = emitted_facts(visible_rows)
    index = _index(items)
    forms = entity_forms(stated)
    mentions = graph_mentions(visible_rows, forms, aliases=type_aliases(extracted, forms))
    found_mentions = {(doc, entity) for (doc, _), entities in mentions.items() for entity in entities}
    exists = {entity for _, entity in found_mentions}
    counts: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    seen: set[tuple[str, str]] = set()
    for fact in stated:
        docs = sorted(doc for doc in _documents(fact) if readable(doc))
        if not docs:
            continue
        if not fact.get(MENTION_ONLY):
            hits = {items[i].doc for i in index.candidates(fact) if _matches(fact, items[i])}
            kind = "attr" if str(fact["object"]).startswith(VALUE_PREFIX) else "edge"
            for doc in docs:
                for metric in (kind, "fact"):
                    counts[doc][metric][0] += 1
                    counts[doc][metric][1] += doc in hits
        for side in ("subject", "object"):
            entity = str(fact[side])
            if entity.startswith(VALUE_PREFIX):
                continue
            for doc in docs:
                if (doc, entity) in seen:
                    continue
                seen.add((doc, entity))
                if fact.get(MENTION_ONLY):
                    counts[doc][PASSING_METRIC][0] += 1
                    counts[doc][PASSING_METRIC][1] += (doc, entity) in found_mentions
                    continue
                counts[doc]["entity"][0] += 1
                counts[doc]["entity"][1] += (doc, entity) in found_mentions
                counts[doc]["entity_exists"][0] += 1
                counts[doc]["entity_exists"][1] += entity in exists
    for doc, _, _, share in mention_shares(mentions):
        counts[doc][SPLIT_METRIC][0] += 1
        counts[doc][SPLIT_METRIC][1] += share
    if unrepresentable is not None:
        for doc in sorted(set(counts) | set(unrepresentable)):
            if not readable(doc):
                continue
            gaps = float(unrepresentable.get(doc, 0))
            in_ontology, located = counts[doc]["fact"]
            counts[doc][COVERAGE_METRIC] = [in_ontology + gaps, located]
            counts[doc][GAP_METRIC] = [in_ontology + gaps, gaps]
    return {
        doc: Unit(doc, {metric: (pair[0], pair[1]) for metric, pair in counts.get(doc, {}).items()})
        for doc in documents
    }
