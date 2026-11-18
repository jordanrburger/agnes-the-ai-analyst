from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.eval.corpus_helpers.vocab import slugify
from src.corporate_memory.check_expect import normalise_text

IDENTITY_ATTRS = frozenset({"id", "name", "title", "label"})
VALUE_PREFIX = "value:"
_NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|k|m)?(?![\w])")
_SCALE = {"k": 1_000.0, "thousand": 1_000.0, "m": 1_000_000.0, "million": 1_000_000.0}
_LABELLED_NUMBER = re.compile(r"[^\W\d_]+ (\d+)")


@dataclass(frozen=True)
class Emitted:
    kind: str
    name: str
    subject: str
    object_slug: str | None
    value: str | None
    doc: str
    context: str = ""
    evidence: str = ""
    subject_id: str = ""
    object_id: str = ""


def _slug(entity_id: Any) -> str:
    return str(entity_id or "").split(":", 1)[-1]


def _quotes(claim: Mapping[str, Any]) -> list[str]:
    return [str(e.get("quote") or "") for e in claim.get("evidence") or [] if isinstance(e, Mapping)]


def _context(claim: Mapping[str, Any], *parts: Any) -> str:
    attrs = claim.get("attrs") or {}
    names = [str(attrs[key]) for key in IDENTITY_ATTRS if attrs.get(key)]
    return normalise_text(" ".join([*_quotes(claim), *names, *map(str, parts)]))


def _attr_items(
    claim: Mapping[str, Any],
    prefix: Any,
    ids: tuple[Any, Any],
    doc: str,
    context: str,
) -> list[Emitted]:
    evidence = normalise_text(" ".join(_quotes(claim)))
    subject_id, object_id = (str(i or "") for i in ids)
    target = _slug(object_id) if object_id else None
    return [
        Emitted(
            "attr",
            f"{prefix}.{attr}",
            _slug(subject_id),
            target,
            normalise_text(str(value)),
            doc,
            context,
            evidence,
            subject_id,
            object_id,
        )
        for attr, value in (claim.get("attrs") or {}).items()
        if attr not in IDENTITY_ATTRS and value not in (None, "", [], {})
    ]


def emitted_facts(extracted: Iterable[Mapping[str, Any]]) -> list[Emitted]:
    out: list[Emitted] = []
    for row in extracted:
        doc = str(row.get("doc_id"))
        for edge in row.get("edges") or []:
            src, dst = _slug(edge.get("src")), _slug(edge.get("dst"))
            context = _context(edge, edge.get("src"), edge.get("dst"))
            ids = (edge.get("src"), edge.get("dst"))
            out.append(
                Emitted(
                    "edge",
                    str(edge.get("type")),
                    src,
                    dst,
                    None,
                    doc,
                    context,
                    subject_id=str(ids[0] or ""),
                    object_id=str(ids[1] or ""),
                )
            )
            out.extend(_attr_items(edge, edge.get("type"), ids, doc, context))
        for node in row.get("nodes") or []:
            context = _context(node, node.get("id"))
            out.extend(_attr_items(node, node.get("type"), (node.get("id"), None), doc, context))
    return out


def _names(emitted: str | None, known: str) -> bool:
    return emitted is not None and emitted in (known, known.rsplit("-", 1)[0])


def _leading_number(emitted: str, known: str) -> bool:
    return emitted == known.split(" ", 1)[0] and any(char.isdigit() for char in emitted)


def _forms(fact: Mapping[str, Any], side: str) -> frozenset[str]:
    known = _slug(fact[side])
    aliases = fact.get(f"{side}_aliases")
    if aliases:
        return frozenset({known, *(slugify(str(alias)) for alias in aliases)})
    return frozenset({known, known.rsplit("-", 1)[0]})


def _same_edge(item: Emitted, relation: str, subjects: frozenset[str], targets: frozenset[str]) -> bool:
    forward = item.subject in subjects and item.object_slug in targets
    if item.name == relation:
        return forward
    return forward or (item.subject in targets and item.object_slug in subjects)


def numbers_in(text: str) -> list[float]:
    found = []
    for digits, scale in _NUMBER.findall(text):
        found.append(float(digits.replace(",", "")) * _SCALE.get(scale, 1.0))
    return found


def _labelled_number(form: str) -> str | None:
    match = _LABELLED_NUMBER.fullmatch(normalise_text(form))
    return match.group(1) if match else None


def _bare_number_matches(fact: Mapping[str, Any], attribute: str, value: str) -> bool:
    if attribute.rsplit(".", 1)[-1] != str(fact["relation"]):
        return False
    return any(value == _labelled_number(str(form)) for form in fact.get("value_forms") or ())


def _value_matches(fact: Mapping[str, Any], value: str) -> bool:
    canonical = fact.get("value")
    if isinstance(canonical, (int, float)) and not isinstance(canonical, bool):
        return any(abs(number - float(canonical)) < 1e-6 for number in numbers_in(value))
    forms = fact.get("value_forms")
    if forms:
        return any(normalise_text(str(form)) in value for form in forms)
    name = normalise_text(str(fact["object_name"]))
    return name in value or _leading_number(value, name)


def _evidence_names_subject(fact: Mapping[str, Any], item: Emitted) -> bool:
    aliases = fact.get("subject_aliases")
    if not aliases or item.doc not in _documents(fact):
        return False
    return any(re.search(rf"(?<!\w){re.escape(normalise_text(str(alias)))}(?!\w)", item.evidence) for alias in aliases)


def _value_names(fact: Mapping[str, Any]) -> frozenset[str]:
    forms = fact.get("value_forms")
    if forms:
        return frozenset({_slug(fact["object"]), *(slugify(str(form)) for form in forms)})
    known = slugify(str(fact["object_name"]))
    return frozenset({known, known.rsplit("-", 1)[0]})


def _matches(fact: Mapping[str, Any], item: Emitted) -> bool:
    relation = str(fact["relation"])
    subjects = _forms(fact, "subject")
    if str(fact["object"]).startswith(VALUE_PREFIX):
        if item.kind == "attr":
            if item.value is None:
                return False
            if not _value_matches(fact, item.value) and not _bare_number_matches(fact, item.name, item.value):
                return False
            return item.subject in subjects or _evidence_names_subject(fact, item)
        return _same_edge(item, relation, subjects, _value_names(fact))
    if item.kind == "edge":
        return _same_edge(item, relation, subjects, _forms(fact, "object"))
    if item.subject not in subjects or item.value is None:
        return False
    aliases = fact.get("object_aliases") or [fact["object_name"]]
    return any(normalise_text(str(alias)) in item.value for alias in aliases)


def _documents(fact: Mapping[str, Any]) -> frozenset[str]:
    return frozenset(str(doc) for doc in fact.get("docs") or [fact["doc"]])


@dataclass(frozen=True)
class _Index:
    by_name: Mapping[str, Sequence[int]]
    attrs_by_doc: Mapping[str, Sequence[int]]

    def candidates(self, fact: Mapping[str, Any]) -> set[int]:
        found: set[int] = set()
        for form in _forms(fact, "subject"):
            found.update(self.by_name.get(slugify(form), ()))
        if fact.get("subject_aliases"):
            for doc in _documents(fact):
                found.update(self.attrs_by_doc.get(doc, ()))
        return found


def _index(items: Sequence[Emitted]) -> _Index:
    by_name: dict[str, list[int]] = defaultdict(list)
    attrs_by_doc: dict[str, list[int]] = defaultdict(list)
    for position, item in enumerate(items):
        by_name[slugify(item.subject)].append(position)
        if item.object_slug:
            by_name[slugify(item.object_slug)].append(position)
        if item.kind == "attr":
            attrs_by_doc[item.doc].append(position)
    return _Index(by_name, attrs_by_doc)


def entity_forms(facts: Iterable[Mapping[str, Any]]) -> dict[str, frozenset[str]]:
    forms: dict[str, frozenset[str]] = {}
    for fact in facts:
        for side in ("subject", "object"):
            entity = str(fact[side])
            if not entity.startswith(VALUE_PREFIX):
                forms[entity] = _forms(fact, side)
    return forms


def saved_ids(extracted: Iterable[Mapping[str, Any]]) -> set[str]:
    return {
        str(entity_id)
        for row in extracted
        for entity_id in [
            *(node.get("id") for node in row.get("nodes") or []),
            *(edge.get(side) for edge in row.get("edges") or [] for side in ("src", "dst")),
        ]
        if entity_id
    }


def _entity_ids(facts: Sequence[Mapping[str, Any]], extracted: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    ids = saved_ids(extracted)
    by_type: dict[str, list[str]] = defaultdict(list)
    for entity_id in ids:
        by_type[entity_id.split(":", 1)[0]].append(entity_id)
    known = entity_forms(facts)
    return {
        entity: sorted(i for i in by_type.get(entity.split(":", 1)[0], ()) if _slug(i) in known[entity])
        for entity in sorted(known)
    }


def _split_entities(facts: Sequence[Mapping[str, Any]], extracted: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    return {entity: names for entity, names in _entity_ids(facts, extracted).items() if len(names) > 1}


def _period_forms(period: Any) -> list[str]:
    year = str(period)
    return [year, f"fy{year}", f"fy{year[2:]}"] if len(year) == 4 and year.isdigit() else [year]


def _kept(wanted: Iterable[Any], items: Iterable[Emitted]) -> bool:
    terms = [normalise_text(str(term)) for term in wanted]
    return any(any(term in normalise_text(f"{i.name} {i.context} {i.value or ''}") for term in terms) for i in items)


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def edge_types_accepted(
    facts: Sequence[Mapping[str, Any]], items: Sequence[Emitted], index: _Index
) -> dict[str, frozenset[str]]:
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for fact in facts:
        documents = _documents(fact)
        for i in index.candidates(fact):
            item = items[i]
            if item.kind == "edge" and item.doc in documents and _matches(fact, item):
                counts[str(fact["relation"])][item.name] += 1
    accepted: dict[str, frozenset[str]] = {}
    for relation, by_name in counts.items():
        top = max(by_name.values())
        accepted[relation] = frozenset(name for name, n in by_name.items() if n == top)
    return accepted


def _type_ok(item: Emitted, relation: str, accepted: Mapping[str, frozenset[str]]) -> bool:
    return item.kind != "edge" or relation not in accepted or item.name in accepted[relation]


def score_extraction(
    facts: Sequence[Mapping[str, Any]], extracted: Sequence[Mapping[str, Any]], heldout: Iterable[str] = ()
) -> dict[str, Any]:
    items = emitted_facts(extracted)
    index = _index(items)
    held = set(heldout)
    known: Counter[str] = Counter()
    found: Counter[str] = Counter()
    split_known: Counter[str] = Counter()
    split_found: Counter[str] = Counter()
    correct: set[int] = set()
    maps_to: dict[str, Counter[str]] = defaultdict(Counter)
    missed: list[str] = []
    periods_found = periods_kept = qualifiers_found = qualifiers_kept = 0
    accepted = edge_types_accepted(facts, items, index)
    wrong_type: set[int] = set()
    found_only_under_wrong_type = 0
    for fact in facts:
        relation = str(fact["relation"])
        split = "heldout" if fact["id"] in held else "train"
        known[relation] += 1
        split_known[split] += 1
        matched = {i for i in index.candidates(fact) if _matches(fact, items[i])}
        hits = {i for i in matched if _type_ok(items[i], relation, accepted)}
        wrong_type |= matched - hits
        if matched and not hits:
            found_only_under_wrong_type += 1
        correct |= hits
        for position in hits:
            maps_to[items[position].name][relation] += 1
        documents = _documents(fact)
        located = [items[i] for i in hits if items[i].doc in documents]
        if not located:
            missed.append(str(fact["id"]))
            continue
        found[relation] += 1
        split_found[split] += 1
        if fact.get("period"):
            periods_found += 1
            periods_kept += _kept(_period_forms(fact["period"]), located)
        if fact.get("qualifier"):
            qualifiers_found += 1
            qualifiers_kept += _kept(fact.get("qualifier_aliases") or [fact["qualifier"]], located)
    wrong_type -= correct
    emitted: Counter[str] = Counter(item.name for item in items)
    right: Counter[str] = Counter(items[index].name for index in correct)
    return {
        "note": (
            "Graded against facts.jsonl: a fact counts as found when the document facts.jsonl names for it yields its "
            "subject and object together as an edge or an attribute. An edge counts only under the edge type most of that "
            "fact type's edges use (edge_types_accepted); one matching only under another type is a wrong-type edge, "
            "counted in wrong_type_edges and against precision. An edge that "
            "uses the fact's own relation name must also point the same way. An id may drop the known name's last word, so "
            "region:prairie names the Prairie region, and a value may be its complete leading number, so 4.5 names 4.5 out "
            "of 5 and 4 does not; entities_with_split_ids lists every entity found under more than one id of a type. "
            "Anything matching no fact counts against "
            "precision, so a true statement facts.jsonl does not list lowers it. A fixture may add docs, aliases and "
            "a canonical value to a fact: any listed document counts, any listed name counts in place of the last-word "
            "rule, numbers compare by value in any format, and a claim whose evidence names the subject counts, which "
            "covers a fact the ontology hung on a contract node. Recall ignores period and qualifier; "
            "period_kept and qualifier_kept say how many found facts still carry theirs."
        ),
        "recall": _rate(sum(found.values()), sum(known.values())),
        "precision": _rate(len(correct), len(items)),
        "facts_known": sum(known.values()),
        "facts_found": sum(found.values()),
        "emitted": len(items),
        "emitted_correct": len(correct),
        "period_kept": {"found": periods_found, "kept": periods_kept},
        "qualifier_kept": {"found": qualifiers_found, "kept": qualifiers_kept},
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
        "edge_types_accepted": {relation: sorted(names) for relation, names in sorted(accepted.items())},
        "wrong_type_edges": len(wrong_type),
        "facts_found_only_under_wrong_type": found_only_under_wrong_type,
    }


def _ids_for(item: Emitted, forms: frozenset[str], side: str) -> list[str]:
    named = [i for i in (item.subject_id, item.object_id) if i and _slug(i) in forms]
    if named:
        return named
    return [item.subject_id] if side == "subject" and item.subject_id else []


def case_completeness(
    facts: Sequence[Mapping[str, Any]],
    extracted: Sequence[Mapping[str, Any]],
    evidence: Iterable[Mapping[str, Any]],
    node_of: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    node = node_of or (lambda emitted_id: emitted_id)
    items = emitted_facts(extracted)
    index = _index(items)
    by_id = {str(fact["id"]): fact for fact in facts}
    entity_nodes = {entity: {node(i) for i in ids} for entity, ids in _entity_ids(facts, extracted).items()}
    accepted = edge_types_accepted(facts, items, index)
    located: dict[str, list[Emitted]] = {}

    def found(fact_id: str) -> list[Emitted]:
        if fact_id not in located:
            fact = by_id[fact_id]
            documents = _documents(fact)
            located[fact_id] = [
                items[i]
                for i in index.candidates(fact)
                if items[i].doc in documents
                and _matches(fact, items[i])
                and _type_ok(items[i], str(fact["relation"]), accepted)
            ]
        return located[fact_id]

    cases: list[dict[str, Any]] = []
    for row in sorted(evidence, key=lambda r: str(r["case_id"])):
        needed = [str(fact_id) for fact_id in row["required_facts"]]
        holders: dict[str, Counter[str]] = defaultdict(Counter)
        placed: dict[str, list[tuple[str, frozenset[str], str]]] = defaultdict(list)
        for fact_id in needed:
            fact = by_id[fact_id]
            for side in ("subject", "object"):
                entity = str(fact.get(side) or "")
                if not entity or entity.startswith(VALUE_PREFIX):
                    continue
                forms = _forms(fact, side)
                nodes = {node(i) for item in found(fact_id) for i in _ids_for(item, forms, side)}
                if nodes:
                    holders[entity].update(nodes)
                    placed[fact_id].append((entity, forms, side))
        main = {entity: min(counts, key=lambda n: (-counts[n], n)) for entity, counts in holders.items()}
        stranded = {
            fact_id
            for fact_id, sides in placed.items()
            if not any(
                all(main[entity] in {node(i) for i in _ids_for(item, forms, side)} for entity, forms, side in sides)
                for item in found(fact_id)
            )
        }
        entities = {
            str(by_id[fact_id][side])
            for fact_id in needed
            for side in ("subject", "object")
            if by_id[fact_id].get(side) and not str(by_id[fact_id][side]).startswith(VALUE_PREFIX)
        }
        cases.append(
            {
                "case_id": str(row["case_id"]),
                "tier": str(row["case_id"]).rsplit("/", 1)[-1],
                "needed": len(needed),
                "missing": sum(not found(fact_id) for fact_id in needed),
                "split_entities": sum(len(entity_nodes.get(entity, ())) > 1 for entity in entities),
                "stranded_facts": len(stranded),
            }
        )
    tiers: dict[str, Counter[str]] = defaultdict(Counter)
    for case in cases:
        tier = tiers[case["tier"]]
        complete = case["missing"] == 0
        tier["cases"] += 1
        tier["complete"] += complete
        tier["unsplit"] += case["split_entities"] == 0
        tier["complete_and_unsplit"] += complete and case["split_entities"] == 0
        tier["complete_on_one_node"] += complete and case["stranded_facts"] == 0
    return {
        "note": (
            "A case is complete when the build yields every fact its answer needs (the facts case_evidence.jsonl "
            "lists), found as recall counts it. Split entities counts the case's entities held by more than one "
            "node, and unsplit means none. Stranded facts counts needed facts that do not sit on the node holding "
            "most of their entity's needed facts, so complete on one node means an answer can read every needed fact "
            "from one node per entity. Complete and unsplit is the strictest bar."
        ),
        "entities_split": sum(len(nodes) > 1 for nodes in entity_nodes.values()),
        "by_tier": {tier: dict(counts) for tier, counts in sorted(tiers.items())},
        "cases": cases,
    }


def _completeness_lines(title: str, completeness: Mapping[str, Any]) -> list[str]:
    lines = [
        "",
        f"## {title}",
        "",
        f"- {completeness['note']}",
        f"- **Entities held by more than one node:** {completeness['entities_split']}",
        "",
        "| Tier | Cases | Complete | Complete on one node | Unsplit | Complete and unsplit |",
        "|---|---|---|---|---|---|",
    ]
    for tier, row in completeness["by_tier"].items():
        lines.append(
            f"| {tier} | {row['cases']} | {row.get('complete', 0)} | {row.get('complete_on_one_node', 0)} | "
            f"{row.get('unsplit', 0)} | {row.get('complete_and_unsplit', 0)} |"
        )
    lines += ["", "| Case | Facts needed | Missing | Split entities | Stranded facts |", "|---|---|---|---|---|"]
    for case in completeness["cases"]:
        lines.append(
            f"| {case['case_id']} | {case['needed']} | {case['missing']} | {case['split_entities']} | "
            f"{case['stranded_facts']} |"
        )
    return lines


def score_markdown(score: Mapping[str, Any]) -> str:
    lines = [
        "## Extraction score (separate from the Test B verdict)",
        "",
        f"- **Recall:** {score['recall']} ({score['facts_found']} of {score['facts_known']} facts)",
        f"- **Precision:** {score['precision']} ({score['emitted_correct']} of {score['emitted']} emitted)",
        f"- **Recall by split:** {dict(score['recall_by_split'])}",
        f"- **Entities with split ids:** {len(score['entities_with_split_ids'])}",
        f"- **Wrong-type edges:** {score.get('wrong_type_edges', 0)} "
        f"({score.get('facts_found_only_under_wrong_type', 0)} facts matched only under a wrong type)",
        f"- **Edge types accepted:** {dict(score.get('edge_types_accepted') or {})}",
        f"- **Period kept on found facts:** {score['period_kept']['kept']} of {score['period_kept']['found']}",
        f"- **Qualifier kept on found facts:** {score['qualifier_kept']['kept']} of {score['qualifier_kept']['found']}",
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
    if score.get("case_completeness"):
        lines += _completeness_lines("Case completeness", score["case_completeness"])
    graph = score.get("graph")
    if graph:
        lines += _completeness_lines("Case completeness on the loaded graph", graph["case_completeness"])
        lines += [
            "",
            f"- **Merges by the resolver:** {graph['resolver_merges'] or 'none'}",
            f"- **Possible-duplicate review edges:** {graph['duplicate_review_edges']}",
            f"- **Nodes holding names of more than one known entity:** {graph['mixed_nodes']}",
        ]
    return "\n".join(lines) + "\n"
