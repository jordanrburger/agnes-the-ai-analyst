from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.facts.match_keys import (
    ALIAS,
    IDENTIFIER,
    INITIAL_FORM,
    INITIAL_INDEX,
    NAME,
    PERSON_NAME,
    MatchKey,
    TypeIdentity,
    clashing_identifier,
    held_identifier_values,
    match_keys,
    slug,
    tokens,
)
from src.facts.resolution import (
    DEFAULT_MAX_BLOCK,
    Name,
    candidate_pairs,
    classify,
    cluster,
    fact_level_summary,
    normalize,
)

MERGE_PLAN_TIER = "exact_core"
CSV_COLUMNS = (
    "type",
    "canonical_id",
    "canonical_name",
    "canonical_claims",
    "canonical_edges",
    "merged_id",
    "merged_name",
    "merged_claims",
    "merged_edges",
    "disjoint_evidence",
    "evidence_unknown",
    "allow_disjoint",
)


def evidence_collections(conn, fact_ids: Sequence[str]) -> dict[str, frozenset]:
    if not fact_ids:
        return {}
    rows = conn.execute(
        sa.text(
            "SELECT fact_id, corpus_id FROM claims WHERE fact_id = ANY(:ids) "
            "UNION "
            "SELECT f.id, c.corpus_id FROM nodes f "
            "  JOIN edges e ON (e.src = f.id OR e.dst = f.id) "
            "  JOIN claims c ON c.edge_id = e.id "
            "WHERE f.id = ANY(:ids) "
            "  AND NOT EXISTS ("
            "    SELECT 1 FROM corrections co "
            "    WHERE co.subject_kind = 'edge' AND co.subject_id = e.id "
            "      AND co.verdict IN ('wrong', 'restricted')"
            "  )"
        ),
        {"ids": list(fact_ids)},
    ).all()
    out: dict[str, set] = defaultdict(set)
    for fact_id, corpus_id in rows:
        out[fact_id].add(corpus_id)
    return {k: frozenset(v) for k, v in out.items()}


def _slugify(text: str) -> str:
    return "-".join("".join(ch.lower() if ch.isalnum() else " " for ch in text).split())


def parse_anchors(lines: Iterable[str]) -> list[Name]:
    anchors: list[Name] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        type_, sep, slug = line.partition(":")
        name = normalize(f"{type_}:{_slugify(slug)}") if sep else normalize(f"anchor:{_slugify(line)}", type="*")
        if name is not None:
            anchors.append(name)
    return anchors


def _matching_anchors(aliases: Sequence[str], type_: str, anchors: Sequence[Name]) -> set[str]:
    names = [n for n in (normalize(a, type=type_) for a in aliases) if n is not None]
    matched: set[str] = set()
    for anchor in anchors:
        if anchor.type not in ("*", type_) or not anchor.core:
            continue
        for name in names:
            verdict = classify(name, anchor)
            if name.core == anchor.core or (verdict is not None and verdict[0] == MERGE_PLAN_TIER):
                matched.add(anchor.slug)
                break
    return matched


def _node_counts(conn, fact_ids: Sequence[str]) -> dict[str, dict[str, int]]:
    counts = {fid: {"claims": 0, "edges": 0} for fid in fact_ids}
    for fid, n in conn.execute(
        sa.text("SELECT fact_id, COUNT(*) FROM claims WHERE fact_id = ANY(:ids) GROUP BY fact_id"),
        {"ids": list(fact_ids)},
    ).all():
        counts[fid]["claims"] = int(n)
    for fid, n in conn.execute(
        sa.text(
            "SELECT n.id, COUNT(*) FROM unnest(CAST(:ids AS TEXT[])) AS n(id) "
            "JOIN edges e ON e.src = n.id OR e.dst = n.id GROUP BY n.id"
        ),
        {"ids": list(fact_ids)},
    ).all():
        counts[fid]["edges"] = int(n)
    return counts


def _display_name(aliases: Iterable[str]) -> str:
    ordered = sorted(aliases, key=lambda a: (len(a), a))
    return ordered[0] if ordered else ""


def build_plan(conn, *, anchors: Sequence[Name] | None = None, max_block: int = DEFAULT_MAX_BLOCK) -> dict[str, Any]:
    rows = conn.execute(sa.text("SELECT type, natural_key, fact_id FROM node_aliases")).mappings().all()
    fact_counts = dict(conn.execute(sa.text("SELECT type, COUNT(*) FROM nodes GROUP BY type")).all())
    by_type: dict[str, dict[str, str]] = defaultdict(dict)
    names_by_type: dict[str, list[Name]] = defaultdict(list)
    aliases_by_fact: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        by_type[row["type"]][row["natural_key"]] = row["fact_id"]
        aliases_by_fact[row["fact_id"]].append(row["natural_key"])
        name = normalize(row["natural_key"], type=row["type"])
        if name is not None:
            names_by_type[row["type"]].append(name)

    merges: list[dict[str, Any]] = []
    excluded = {"no_anchor": 0, "ambiguous_anchor": 0}
    skipped_blocks: list[dict[str, Any]] = []
    for type_, names in sorted(names_by_type.items()):
        pairs, skipped = candidate_pairs(names, max_block=max_block, report_skipped=True)
        skipped_blocks.extend({"type": type_, "key": key, "size": size} for key, size in skipped)
        clusters = cluster(names, pairs, tiers=(MERGE_PLAN_TIER,))
        summary = fact_level_summary(clusters, by_type[type_], total_facts=fact_counts.get(type_, len(names)))
        for member in summary["members"]:
            anchor = None
            if anchors is not None:
                matched = _matching_anchors(member["aliases"], type_, anchors)
                if not matched:
                    excluded["no_anchor"] += 1
                    continue
                if len(matched) > 1:
                    excluded["ambiguous_anchor"] += 1
                    continue
                anchor = next(iter(matched))
            merges.append(_plan_entry(conn, type_, member["fact_ids"], aliases_by_fact, anchor))

    merges.sort(key=lambda entry: (entry["type"], entry["canonical_name"]))
    return {
        "tier": MERGE_PLAN_TIER,
        "anchors_applied": anchors is not None,
        "merges": merges,
        "excluded": excluded,
        "skipped_blocks": skipped_blocks,
        "totals": {
            "merges": len(merges),
            "nodes_to_remove": sum(len(entry["merged"]) for entry in merges),
            "disjoint": sum(1 for entry in merges for m in entry["merged"] if m["disjoint_evidence"]),
        },
    }


def _plan_entry(
    conn, type_: str, fact_ids: Sequence[str], aliases_by_fact: dict[str, list[str]], anchor: str | None
) -> dict[str, Any]:
    counts = _node_counts(conn, fact_ids)
    collections = evidence_collections(conn, fact_ids)
    ordered = sorted(
        fact_ids,
        key=lambda fid: (
            -(counts[fid]["claims"] + counts[fid]["edges"]),
            len(_display_name(aliases_by_fact.get(fid, []))),
            fid,
        ),
    )
    canonical_id = ordered[0]
    canonical_collections = collections.get(canonical_id, frozenset())
    merged = []
    for fid in ordered[1:]:
        theirs = collections.get(fid, frozenset())
        unknown = not canonical_collections or not theirs
        merged.append(
            {
                "id": fid,
                "name": _display_name(aliases_by_fact.get(fid, [])),
                "aliases": sorted(aliases_by_fact.get(fid, [])),
                "claims": counts[fid]["claims"],
                "edges": counts[fid]["edges"],
                "disjoint_evidence": not unknown and not (canonical_collections & theirs),
                "evidence_unknown": unknown,
                "allow_disjoint": False,
                "drop_internal_edges": False,
                "keep_canonical_attr_values": False,
            }
        )
    entry = {
        "type": type_,
        "canonical_id": canonical_id,
        "canonical_name": _display_name(aliases_by_fact.get(canonical_id, [])),
        "canonical_aliases": sorted(aliases_by_fact.get(canonical_id, [])),
        "canonical_claims": counts[canonical_id]["claims"],
        "canonical_edges": counts[canonical_id]["edges"],
        "merged": merged,
    }
    if anchor is not None:
        entry["anchor"] = anchor
    return entry


def redact_plan(plan: dict[str, Any], hide) -> dict[str, Any]:
    out = {
        **plan,
        "skipped_blocks": [{**b, "key": hide(b["key"])} for b in plan.get("skipped_blocks", [])],
        "merges": [],
    }
    for entry in plan.get("merges", []):
        redacted = {
            **entry,
            "canonical_name": hide(entry["canonical_name"]),
            "canonical_aliases": [hide(a) for a in entry["canonical_aliases"]],
            "merged": [
                {**m, "name": hide(m["name"]), "aliases": [hide(a) for a in m["aliases"]]} for m in entry["merged"]
            ],
        }
        if "anchor" in redacted:
            redacted["anchor"] = hide(redacted["anchor"])
        out["merges"].append(redacted)
    if "identity_suggestions" in plan:
        out["identity_suggestions"] = [
            {
                **s,
                "examples": [[hide(n) for n in pair] for pair in s.get("examples", [])],
                "conflict_examples": [
                    {**c, "pair": [hide(n) for n in c["pair"]]} for c in s.get("conflict_examples", [])
                ],
            }
            for s in plan["identity_suggestions"]
        ]
    return out


def plan_to_csv(plan: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for entry in plan.get("merges", []):
        for merged in entry["merged"]:
            writer.writerow(
                {
                    "type": entry["type"],
                    "canonical_id": entry["canonical_id"],
                    "canonical_name": entry["canonical_name"],
                    "canonical_claims": entry["canonical_claims"],
                    "canonical_edges": entry["canonical_edges"],
                    "merged_id": merged["id"],
                    "merged_name": merged["name"],
                    "merged_claims": merged["claims"],
                    "merged_edges": merged["edges"],
                    "disjoint_evidence": merged["disjoint_evidence"],
                    "evidence_unknown": merged["evidence_unknown"],
                    "allow_disjoint": merged["allow_disjoint"],
                }
            )
    return buffer.getvalue()


RESOLUTION_PLAN_TIER = "match_keys"
_SUGGESTION_MIN_NODES = 5
_SUGGESTION_MIN_UNIQUE_SHARE = 0.95
_PERSON_SHAPE_SHARE = 0.9
_PERSON_MAX_TOKENS = 4
_ROLE_ORDER = (IDENTIFIER, ALIAS, PERSON_NAME)
_SUGGESTION_EXAMPLES = 3
_NAME_JOINERS = re.compile("[-'\u2019]")


ClaimValues = Mapping[str, Mapping[str, frozenset[str]]]


def _fact_attrs(conn) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, frozenset[str]]]]:
    out: dict[str, dict[str, Any]] = defaultdict(dict)
    values: dict[str, dict[str, frozenset[str]]] = defaultdict(dict)
    rows = conn.execute(
        sa.text("SELECT fact_id, attrs FROM claims WHERE fact_id IS NOT NULL AND attrs IS NOT NULL ORDER BY id")
    )
    for fact_id, attrs in rows:
        if isinstance(attrs, str):
            try:
                attrs = json.loads(attrs)
            except ValueError:
                continue
        if isinstance(attrs, dict):
            kept = {k: v for k, v in attrs.items() if v not in (None, "", [], {})}
            out[fact_id].update(kept)
            for name, found in held_identifier_values(kept, kept).items():
                values[fact_id][name] = values[fact_id].get(name, frozenset()) | found
    return out, values


def _keep_apart_groups(conn) -> list[tuple[str, set[str], set[str]]]:
    groups: dict[str, tuple[str, set[str], set[str]]] = {}
    for apart_id, side, type_, natural_key in conn.execute(
        sa.text("SELECT apart_id, side, type, natural_key FROM graph_keep_apart")
    ).all():
        _, left, right = groups.setdefault(apart_id, (type_, set(), set()))
        (right if int(side) else left).add(natural_key)
    return list(groups.values())


@dataclass(frozen=True)
class _Clusters:
    roots: dict[str, str]
    rules: dict[str, set[str]]
    ambiguous_initials: int
    keys: dict[tuple[str, str], list[MatchKey]]
    held_apart: frozenset[tuple[str, str, str]] = frozenset()


def _clusters(
    aliases_by_fact: Mapping[str, Sequence[str]],
    type_by_fact: Mapping[str, str],
    attrs_by_fact: Mapping[str, Mapping[str, Any]],
    identity: Mapping[str, TypeIdentity],
    *,
    initials: bool = True,
    claim_values: ClaimValues | None = None,
    word_order: bool = False,
) -> _Clusters:
    index: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    rules_by_key: dict[tuple[str, str, str], str] = {}
    keys_by_alias: dict[tuple[str, str], list[MatchKey]] = {}
    for fact_id in sorted(aliases_by_fact):
        type_ = type_by_fact[fact_id]
        for natural_key in sorted(aliases_by_fact[fact_id]):
            keys = match_keys(
                natural_key, type_, attrs_by_fact.get(fact_id), identity.get(type_), word_order=word_order
            )
            keys_by_alias[(type_, natural_key)] = keys
            for key in keys:
                if key.automatic:
                    index[(type_, key.kind, key.value)].add(fact_id)
                    rules_by_key.setdefault((type_, key.kind, key.value), key.rule)

    parent: dict[str, str] = {fact_id: fact_id for fact_id in aliases_by_fact}
    held: dict[str, dict[str, frozenset[str]]] = {}
    for fact_id in aliases_by_fact:
        names = (identity.get(type_by_fact[fact_id]) or TypeIdentity()).identifiers
        if claim_values is not None:
            stated = claim_values.get(fact_id) or {}
            values = {name: stated[name] for name in names if stated.get(name)}
        else:
            values = held_identifier_values(attrs_by_fact.get(fact_id) or {}, names)
        if values:
            held[fact_id] = values

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    held_apart: set[tuple[str, str, str]] = set()
    holders: dict[str, list[str]] = {fact_id: [fact_id] for fact_id in held}

    def clash_between(ra: str, rb: str) -> str | None:
        return next(
            (
                found
                for x in holders.get(ra, ())
                for y in holders.get(rb, ())
                if (found := clashing_identifier(held[x], held[y]))
            ),
            None,
        )

    def refused(ra: str, rb: str) -> bool:
        clash = clash_between(ra, rb)
        if clash:
            held_apart.add((clash, min(ra, rb), max(ra, rb)))
        return clash is not None

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra == rb or refused(ra, rb):
            return
        keep, gone = min(ra, rb), max(ra, rb)
        parent[gone] = keep
        moved = holders.pop(gone, [])
        if moved:
            holders.setdefault(keep, []).extend(moved)

    rules: dict[str, set[str]] = defaultdict(set)
    links: dict[str, set[str]] = defaultdict(set)

    def join(facts: Sequence[str], rule: str) -> None:
        ordered = sorted(facts)
        roots = sorted({find(f) for f in ordered})
        named = [r for r in roots if holders.get(r)]
        bare = [r for r in roots if not holders.get(r)]
        for i, other in enumerate(named[1:], 1):
            fits = sorted({find(e) for e in named[:i]} - {find(other)})
            fits = [r for r in fits if not refused(find(other), r)]
            if any(clash_between(a, b) for j, a in enumerate(fits) for b in fits[j + 1 :]):
                continue
            for root in fits:
                union(root, other)
        for other in bare[1:]:
            union(bare[0], other)
        if named and bare:
            links[bare[0]].update(named)
        rules[ordered[0]].add(rule)

    def attach_bare() -> None:
        found: dict[str, set[str]] = defaultdict(set)
        for bare, targets in links.items():
            found[find(bare)].update(find(t) for t in targets)
        links.clear()
        for root, targets in sorted(found.items()):
            ordered = sorted(targets)
            if any(clash_between(a, b) for a in ordered for b in ordered):
                continue
            for target in ordered:
                union(root, target)

    ambiguous_initials = 0
    for (type_, kind, value), facts in sorted(index.items()):
        if kind in (INITIAL_FORM, INITIAL_INDEX) or len(facts) < 2:
            continue
        join(list(facts), rules_by_key[(type_, kind, value)])
    attach_bare()
    for (type_, kind, value), facts in sorted(index.items()):
        if kind != INITIAL_FORM or not initials:
            continue
        people = {find(f) for f in index.get((type_, INITIAL_INDEX, value), ())}
        if len(people) == 1:
            join([*facts, next(iter(people))], rules_by_key[(type_, kind, value)])
        elif len(people) > 1:
            ambiguous_initials += len(facts)
    attach_bare()

    roots = {fact_id: find(fact_id) for fact_id in parent}
    component_rules: dict[str, set[str]] = defaultdict(set)
    for first, rule_set in rules.items():
        component_rules[roots[first]] |= rule_set
    return _Clusters(roots, dict(component_rules), ambiguous_initials, keys_by_alias, frozenset(held_apart))


def resolution_roots(
    aliases_by_fact: Mapping[str, Sequence[str]],
    type_by_fact: Mapping[str, str],
    attrs_by_fact: Mapping[str, Mapping[str, Any]],
    identity: Mapping[str, TypeIdentity],
    *,
    word_order: bool = False,
) -> dict[str, str]:
    return _clusters(aliases_by_fact, type_by_fact, attrs_by_fact, identity, word_order=word_order).roots


def _with_role(identity: TypeIdentity | None, role: str, attr: str) -> TypeIdentity:
    base = identity or TypeIdentity()
    return TypeIdentity(
        identifiers=base.identifiers | ({attr} if role == IDENTIFIER else frozenset()),
        aliases=base.aliases | ({attr} if role == ALIAS else frozenset()),
        person_names=base.person_names | ({attr} if role == PERSON_NAME else frozenset()),
    )


def _scalar_values(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [
        key
        for item in items
        if isinstance(item, (str, int)) and not isinstance(item, bool)
        for key in [slug(item)]
        if key
    ]


def _person_word(word: str) -> bool:
    parts = _NAME_JOINERS.split(word.removesuffix("."))
    return all(part.isalpha() for part in parts)


def _person_shaped(raw: Any) -> bool:
    text = str(raw or "").replace(",", " ")
    words = text.split() if " " in text.strip() else text.split("-")
    return 2 <= len(words) <= _PERSON_MAX_TOKENS and all(_person_word(word) for word in words)


def _name_labels(type_: str, words: Sequence[str]) -> set[str]:
    return {key.value for key in match_keys(f"{type_}:{'-'.join(words)}", type_, None, None) if key.kind == NAME}


def _value_groups(
    value: str, holders: set[str], aliases: Mapping[str, Sequence[str]], base: _Clusters, type_: str
) -> tuple[int, bool]:
    value_words = value.split("-")
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    named = False
    counted: list[str] = []
    for fact_id in sorted(holders):
        names = [tokens(natural_key.partition(":")[2]) for natural_key in aliases[fact_id]]
        if value_words in names:
            named = True
            continue
        labels = {f"root:{base.roots[fact_id]}"}
        for words in names:
            labels |= {f"name:{label}" for label in _name_labels(type_, words)}
            if len(words) > len(value_words) and words[-len(value_words) :] == value_words:
                named = True
                labels |= {f"name:{label}" for label in _name_labels(type_, words[: -len(value_words)])}
        first, *rest = sorted(labels)
        for label in rest:
            ra, rb = find(first), find(label)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
        counted.append(first)
    return len({find(label) for label in counted}), named


def _candidates(
    type_: str,
    facts: Sequence[str],
    aliases: Mapping[str, Sequence[str]],
    attrs: Mapping[str, Mapping[str, Any]],
    base: _Clusters,
    flagged: frozenset[str],
) -> dict[str, dict[str, Any]]:
    carriers: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for fact_id in facts:
        for attr, value in attrs[fact_id].items():
            for key in _scalar_values(value):
                carriers[attr][key].add(fact_id)
    out: dict[str, dict[str, Any]] = {}
    for attr, by_value in sorted(carriers.items()):
        nodes = len(set().union(*by_value.values()))
        if attr in flagged or attr == "name" or nodes < _SUGGESTION_MIN_NODES:
            continue
        counted = 0
        named_nodes = 0
        for value, holders in by_value.items():
            groups, named = _value_groups(value, holders, aliases, base, type_)
            counted += max(1, groups)
            named_nodes += int(named and len(holders) > 1)
        share = len(by_value) / counted
        if share >= _SUGGESTION_MIN_UNIQUE_SHARE:
            out[attr] = {
                "roles": (IDENTIFIER, ALIAS),
                "nodes": nodes,
                "distinct_share": round(share, 3),
                "named_nodes": named_nodes,
            }
    if "name" not in flagged:
        shaped = sum(
            1
            for fact_id in facts
            if _person_shaped(attrs[fact_id].get("name") or min(aliases[fact_id]).partition(":")[2].replace("-", " "))
        )
        if shaped / len(facts) >= _PERSON_SHAPE_SHARE:
            out["name"] = {
                "roles": (PERSON_NAME, ALIAS),
                "nodes": len(facts),
                "person_shaped_share": round(shaped / len(facts), 3),
            }
    return out


def _joins(before: _Clusters, after: _Clusters) -> int:
    return sum(len(group) - 1 for group in _joined_groups(before, after))


def _joined_groups(before: _Clusters, after: _Clusters) -> list[list[str]]:
    groups: dict[str, set[str]] = defaultdict(set)
    for fact_id, root in after.roots.items():
        groups[root].add(before.roots[fact_id])
    return sorted(sorted(members) for members in groups.values() if len(members) > 1)


def _describe(
    groups: list[list[str]],
    before: _Clusters,
    after: _Clusters,
    aliases: Mapping[str, Sequence[str]],
) -> dict[str, Any]:
    names: dict[str, list[str]] = defaultdict(list)
    for fact_id, root in before.roots.items():
        names[root].extend(aliases[fact_id])
    label = {root: min(found) for root, found in names.items()}
    examples: list[list[str]] = []
    for members in groups:
        ordered = sorted(members, key=label.__getitem__)
        examples.append([label[ordered[0]], label[ordered[1]]])

    def pairs(clusters: _Clusters) -> set[tuple[str, tuple[str, ...]]]:
        return {(attr, tuple(sorted((min(aliases[a]), min(aliases[b]))))) for attr, a, b in clusters.held_apart}

    conflicts: list[dict[str, Any]] = [
        {"attr": attr, "pair": list(pair)} for attr, pair in sorted(pairs(after) - pairs(before))
    ]
    return {
        "examples": sorted(examples)[:_SUGGESTION_EXAMPLES],
        "conflicts": len(conflicts),
        "conflict_examples": sorted(conflicts, key=lambda c: c["pair"])[:_SUGGESTION_EXAMPLES],
    }


def _initial_joins(groups: list[list[str]], before: _Clusters, plain: _Clusters) -> int:
    plain_roots: dict[str, set[str]] = defaultdict(set)
    for fact_id, root in before.roots.items():
        plain_roots[root].add(plain.roots[fact_id])
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    total = 0
    for members in groups:
        for member in members:
            first, *rest = sorted(plain_roots[member])
            for other in rest:
                ra, rb = find(first), find(other)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
        total += len({find(min(plain_roots[member])) for member in members}) - 1
    return total


def identity_suggestions(
    aliases_by_fact: Mapping[str, Sequence[str]],
    attrs_by_fact: Mapping[str, Mapping[str, Any]],
    type_by_fact: Mapping[str, str],
    identity: Mapping[str, TypeIdentity],
    claim_values: ClaimValues | None = None,
    word_order: bool = False,
) -> list[dict[str, Any]]:
    facts_by_type: dict[str, list[str]] = defaultdict(list)
    for fact_id in sorted(aliases_by_fact):
        if fact_id in type_by_fact:
            facts_by_type[type_by_fact[fact_id]].append(fact_id)
    out: list[dict[str, Any]] = []
    for type_, facts in sorted(facts_by_type.items()):
        if len(facts) < _SUGGESTION_MIN_NODES:
            continue
        aliases = {f: aliases_by_fact[f] for f in facts}
        types = dict.fromkeys(facts, type_)
        attrs = {f: attrs_by_fact.get(f) or {} for f in facts}
        current = identity.get(type_) or TypeIdentity()
        flagged = current.identifiers | current.aliases | current.person_names
        state = _clusters(aliases, types, attrs, {type_: current}, claim_values=claim_values, word_order=word_order)
        candidates = _candidates(type_, facts, aliases, attrs, state, flagged)
        accepted: list[tuple[dict[str, Any], list[list[str]], _Clusters, _Clusters]] = []
        while candidates:
            best: tuple[tuple[int, int, str], str, str, dict[str, int], _Clusters] | None = None
            for attr, candidate in sorted(candidates.items()):
                tried = {
                    role: _clusters(
                        aliases,
                        types,
                        attrs,
                        {type_: _with_role(current, role, attr)},
                        claim_values=claim_values,
                        word_order=word_order,
                    )
                    for role in candidate["roles"]
                }
                by_role = {role: _joins(state, clusters) for role, clusters in tried.items()}
                if attr == "name":
                    role = PERSON_NAME
                    eligible = by_role[PERSON_NAME] > by_role[ALIAS]
                else:
                    role = ALIAS if by_role[ALIAS] > by_role[IDENTIFIER] else IDENTIFIER
                    eligible = by_role[role] > 0
                rank = (-by_role[role], _ROLE_ORDER.index(role), attr)
                if eligible and (best is None or rank < best[0]):
                    best = (rank, attr, role, by_role, tried[role])
            if best is None:
                break
            _, attr, role, by_role, after = best
            candidate = candidates.pop(attr)
            entry = {k: v for k, v in candidate.items() if k != "roles"}
            if role == PERSON_NAME:
                plain = _clusters(
                    aliases,
                    types,
                    attrs,
                    {type_: _with_role(current, role, attr)},
                    initials=False,
                    claim_values=claim_values,
                    word_order=word_order,
                )
                entry["initial_only_joins"] = _initial_joins(_joined_groups(state, after), state, plain)
            accepted.append(
                (
                    {
                        "type": type_,
                        "attr": attr,
                        "role": role,
                        **entry,
                        "joins": by_role[role],
                        "joins_by_role": by_role,
                    },
                    _joined_groups(state, after),
                    state,
                    after,
                )
            )
            current = _with_role(current, role, attr)
            state = after
        for suggestion, groups, before, after in accepted:
            out.append({**suggestion, **_describe(groups, before, after, aliases)})
    return out


def build_resolution_plan(conn, *, identity: dict[str, TypeIdentity], word_order: bool = False) -> dict[str, Any]:
    rows = conn.execute(sa.text("SELECT type, natural_key, fact_id FROM node_aliases")).mappings().all()
    attrs_by_fact, claim_values = _fact_attrs(conn)
    kept_apart = _keep_apart_groups(conn)
    aliases_by_fact: dict[str, list[str]] = defaultdict(list)
    type_by_fact: dict[str, str] = {}
    for row in rows:
        aliases_by_fact[row["fact_id"]].append(row["natural_key"])
        type_by_fact[row["fact_id"]] = row["type"]
    clusters = _clusters(
        aliases_by_fact, type_by_fact, attrs_by_fact, identity, claim_values=claim_values, word_order=word_order
    )
    components: dict[str, list[str]] = defaultdict(list)
    for fact_id, root in clusters.roots.items():
        components[root].append(fact_id)

    merges: list[dict[str, Any]] = []
    excluded = {"kept_apart": 0, "different_collections": 0}
    for root, members in sorted(components.items()):
        if len(members) < 2:
            continue
        type_ = type_by_fact[members[0]]
        names = {f: aliases_by_fact.get(f, []) for f in members}
        clash = any(
            (set(names[f]) & left and set(names[g]) & right) or (set(names[f]) & right and set(names[g]) & left)
            for t, left, right in kept_apart
            if t == type_
            for i, f in enumerate(members)
            for g in members[i + 1 :]
        )
        if clash:
            excluded["kept_apart"] += 1
            continue
        entry = _plan_entry(conn, type_, members, aliases_by_fact, None)
        entry["rules"] = sorted(clusters.rules.get(root, set()))
        for merged in entry["merged"]:
            if merged["disjoint_evidence"] or merged["evidence_unknown"]:
                excluded["different_collections"] += 1
        merges.append(entry)

    merges.sort(key=lambda entry: (entry["type"], entry["canonical_name"]))
    rule_counts: dict[str, int] = defaultdict(int)
    for entry in merges:
        for rule in entry["rules"]:
            rule_counts[rule] += len(entry["merged"])
    return {
        "tier": RESOLUTION_PLAN_TIER,
        "anchors_applied": False,
        "merges": merges,
        "excluded": excluded,
        "skipped_blocks": [],
        "ambiguous_initials": clusters.ambiguous_initials,
        "rules": dict(sorted(rule_counts.items())),
        "identity_suggestions": identity_suggestions(
            aliases_by_fact, attrs_by_fact, type_by_fact, identity, claim_values=claim_values, word_order=word_order
        ),
        "keys": clusters.keys,
        "totals": {
            "merges": len(merges),
            "nodes_to_remove": sum(len(entry["merged"]) for entry in merges),
            "disjoint": sum(1 for entry in merges for m in entry["merged"] if m["disjoint_evidence"]),
        },
    }
