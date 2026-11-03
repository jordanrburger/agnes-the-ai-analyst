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


def _same_edge(item: Emitted, relation: str, subject: str, target: str) -> bool:
    if item.name == relation:
        return item.subject == subject and item.object_slug == target
    return {item.subject, item.object_slug} == {subject, target}


def _matches(fact: Mapping[str, Any], item: Emitted) -> bool:
    subject = _slug(fact["subject"])
    relation = str(fact["relation"])
    if str(fact["object"]).startswith(VALUE_PREFIX):
        value = normalise_text(str(fact["object_name"]))
        if item.kind == "attr":
            return item.subject == subject and item.value is not None and value in item.value
        return _same_edge(item, relation, subject, slugify(str(fact["object_name"])))
    target = _slug(fact["object"])
    if item.kind == "edge":
        return _same_edge(item, relation, subject, target)
    return item.subject == subject and item.value is not None and normalise_text(str(fact["object_name"])) in item.value


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def score_extraction(
    facts: Sequence[Mapping[str, Any]], extracted: Sequence[Mapping[str, Any]], heldout: Iterable[str] = ()
) -> dict[str, Any]:
    items = emitted_facts(extracted)
    by_key: dict[str, list[int]] = defaultdict(list)
    for index, item in enumerate(items):
        by_key[item.subject].append(index)
        if item.object_slug:
            by_key[item.object_slug].append(index)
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
        hits = {i for i in by_key.get(_slug(fact["subject"]), ()) if _matches(fact, items[i])}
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
            "uses the fact's own relation name must also point the same way. Anything matching no fact counts against "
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
    }


def score_markdown(score: Mapping[str, Any]) -> str:
    lines = [
        "## Extraction score (separate from the Test B verdict)",
        "",
        f"- **Recall:** {score['recall']} ({score['facts_found']} of {score['facts_known']} facts)",
        f"- **Precision:** {score['precision']} ({score['emitted_correct']} of {score['emitted']} emitted)",
        f"- **Recall by split:** {dict(score['recall_by_split'])}",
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
