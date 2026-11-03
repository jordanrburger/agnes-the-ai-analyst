from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.eval.corpus_helpers.vocab import slugify
from src.corporate_memory.check_expect import normalise_text

IDENTITY_ATTRS = frozenset({"id", "name", "title", "label"})
VALUE_PREFIX = "value:"


@dataclass(frozen=True)
class Emitted:
    kind: str
    name: str
    subject: str
    object_slug: str | None
    value: str | None
    doc: str


def _slug(entity_id: Any) -> str:
    return str(entity_id or "").split(":", 1)[-1]


def emitted_facts(extracted: Iterable[Mapping[str, Any]]) -> list[Emitted]:
    out: list[Emitted] = []
    for row in extracted:
        doc = str(row.get("doc_id"))
        for edge in row.get("edges") or []:
            out.append(
                Emitted("edge", str(edge.get("type")), _slug(edge.get("src")), _slug(edge.get("dst")), None, doc)
            )
        for node in row.get("nodes") or []:
            for attr, value in (node.get("attrs") or {}).items():
                if attr in IDENTITY_ATTRS or value in (None, "", [], {}):
                    continue
                name = f"{node.get('type')}.{attr}"
                out.append(Emitted("attr", name, _slug(node.get("id")), None, normalise_text(str(value)), doc))
    return out


def _names(emitted: str | None, known: str) -> bool:
    return emitted is not None and emitted in (known, known.rsplit("-", 1)[0])


def _leading_number(emitted: str, known: str) -> bool:
    return emitted == known.split(" ", 1)[0] and any(char.isdigit() for char in emitted)


def _same_edge(item: Emitted, relation: str, subject: str, target: str) -> bool:
    forward = _names(item.subject, subject) and _names(item.object_slug, target)
    if item.name == relation:
        return forward
    return forward or (_names(item.subject, target) and _names(item.object_slug, subject))


def _matches(fact: Mapping[str, Any], item: Emitted) -> bool:
    subject = _slug(fact["subject"])
    relation = str(fact["relation"])
    name = str(fact["object_name"])
    if str(fact["object"]).startswith(VALUE_PREFIX):
        if item.kind == "attr":
            if not _names(item.subject, subject) or item.value is None:
                return False
            return normalise_text(name) in item.value or _leading_number(item.value, normalise_text(name))
        return _same_edge(item, relation, subject, slugify(name))
    target = _slug(fact["object"])
    if item.kind == "edge":
        return _same_edge(item, relation, subject, target)
    return _names(item.subject, subject) and item.value is not None and normalise_text(name) in item.value


def _split_entities(facts: Sequence[Mapping[str, Any]], extracted: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    ids = {
        str(entity_id)
        for row in extracted
        for entity_id in [
            *(node.get("id") for node in row.get("nodes") or []),
            *(edge.get(side) for edge in row.get("edges") or [] for side in ("src", "dst")),
        ]
        if entity_id
    }
    entities = {
        str(fact[side]) for fact in facts for side in ("subject", "object") if not str(fact[side]).startswith(VALUE_PREFIX)
    }
    forms = {
        entity: sorted(i for i in ids if i.split(":", 1)[0] == entity.split(":", 1)[0] and _names(_slug(i), _slug(entity)))
        for entity in sorted(entities)
    }
    return {entity: names for entity, names in forms.items() if len(names) > 1}


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def score_extraction(
    facts: Sequence[Mapping[str, Any]], extracted: Sequence[Mapping[str, Any]], heldout: Iterable[str] = ()
) -> dict[str, Any]:
    items = emitted_facts(extracted)
    held = set(heldout)
    known: Counter[str] = Counter()
    found: Counter[str] = Counter()
    split_known: Counter[str] = Counter()
    split_found: Counter[str] = Counter()
    correct: set[int] = set()
    maps_to: dict[str, Counter[str]] = defaultdict(Counter)
    missed: list[str] = []
    for fact in facts:
        relation = str(fact["relation"])
        split = "heldout" if fact["id"] in held else "train"
        known[relation] += 1
        split_known[split] += 1
        hits = {i for i, item in enumerate(items) if _matches(fact, item)}
        correct |= hits
        for index in hits:
            maps_to[items[index].name][relation] += 1
        if not any(items[index].doc == fact["doc"] for index in hits):
            missed.append(str(fact["id"]))
            continue
        found[relation] += 1
        split_found[split] += 1
    emitted: Counter[str] = Counter(item.name for item in items)
    right: Counter[str] = Counter(items[index].name for index in correct)
    return {
        "note": (
            "Graded against facts.jsonl: a fact counts as found when the document facts.jsonl names for it yields its "
            "subject and object together as an edge or an attribute, whatever name the ontology gave it. An edge that "
            "uses the fact's own relation name must also point the same way. An id may drop the known name's last word, so "
            "region:prairie names the Prairie region, and a value may be its complete leading number, so 4.5 names 4.5 out "
            "of 5 and 4 does not; entities_with_split_ids lists every entity found under more than one id of a type. "
            "Anything matching no fact counts against "
            "precision, so a true statement facts.jsonl does not list lowers it."
        ),
        "recall": _rate(sum(found.values()), sum(known.values())),
        "precision": _rate(len(correct), len(items)),
        "facts_known": sum(known.values()),
        "facts_found": sum(found.values()),
        "emitted": len(items),
        "emitted_correct": len(correct),
        "recall_by_split": {split: _rate(split_found[split], split_known[split]) for split in sorted(split_known)},
        "recall_by_fact_type": {
            relation: {
                "known": known[relation],
                "found": found[relation],
                "recall": _rate(found[relation], known[relation]),
            }
            for relation in sorted(known)
        },
        "precision_by_emitted_type": {
            name: {
                "emitted": emitted[name],
                "correct": right[name],
                "precision": _rate(right[name], emitted[name]),
                "fact_types": sorted(maps_to[name]),
            }
            for name in sorted(emitted)
        },
        "missed": sorted(missed),
        "entities_with_split_ids": _split_entities(facts, extracted),
    }


def score_markdown(score: Mapping[str, Any]) -> str:
    lines = [
        "## Extraction score (separate from the Test B verdict)",
        "",
        f"- **Recall:** {score['recall']} ({score['facts_found']} of {score['facts_known']} facts)",
        f"- **Precision:** {score['precision']} ({score['emitted_correct']} of {score['emitted']} emitted)",
        f"- **Recall by split:** {dict(score['recall_by_split'])}",
        f"- **Entities with split ids:** {len(score['entities_with_split_ids'])}",
        f"- {score['note']}",
        "",
        "| Fact type | Known | Found | Recall |",
        "|---|---|---|---|",
    ]
    for relation, row in score["recall_by_fact_type"].items():
        lines.append(f"| {relation} | {row['known']} | {row['found']} | {row['recall']} |")
    lines += ["", "| Emitted type | Emitted | Correct | Precision |", "|---|---|---|---|"]
    for name, row in score["precision_by_emitted_type"].items():
        lines.append(f"| {name} | {row['emitted']} | {row['correct']} | {row['precision']} |")
    return "\n".join(lines) + "\n"
