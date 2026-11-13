from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

import sqlalchemy as sa

from src.facts.match_keys import INITIAL_FORM, INITIAL_INDEX, TypeIdentity, match_keys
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


def _fact_attrs(conn) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = defaultdict(dict)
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
            out[fact_id].update({k: v for k, v in attrs.items() if v not in (None, "", [], {})})
    return out


def _keep_apart_groups(conn) -> list[tuple[str, set[str], set[str]]]:
    groups: dict[str, tuple[str, set[str], set[str]]] = {}
    for apart_id, side, type_, natural_key in conn.execute(
        sa.text("SELECT apart_id, side, type, natural_key FROM graph_keep_apart")
    ).all():
        _, left, right = groups.setdefault(apart_id, (type_, set(), set()))
        (right if int(side) else left).add(natural_key)
    return list(groups.values())


def identifier_suggestions(
    attrs_by_fact: dict[str, dict[str, Any]], type_by_fact: dict[str, str], identity: dict[str, TypeIdentity]
) -> list[dict[str, Any]]:
    seen: dict[tuple[str, str], list[str]] = defaultdict(list)
    for fact_id, attrs in attrs_by_fact.items():
        type_ = type_by_fact.get(fact_id)
        if not type_:
            continue
        for attr, value in attrs.items():
            if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
                seen[(type_, attr)].append(str(value).strip().lower())
    flagged = {(t, a) for t, ident in identity.items() for a in ident.identifiers | ident.aliases | ident.person_names}
    out = []
    for (type_, attr), values in sorted(seen.items()):
        if (type_, attr) in flagged or attr == "name" or len(values) < _SUGGESTION_MIN_NODES:
            continue
        share = len(set(values)) / len(values)
        if share >= _SUGGESTION_MIN_UNIQUE_SHARE:
            out.append({"type": type_, "attr": attr, "nodes": len(values), "distinct_share": round(share, 3)})
    return out


def build_resolution_plan(conn, *, identity: dict[str, TypeIdentity]) -> dict[str, Any]:
    rows = conn.execute(sa.text("SELECT type, natural_key, fact_id FROM node_aliases")).mappings().all()
    attrs_by_fact = _fact_attrs(conn)
    kept_apart = _keep_apart_groups(conn)
    aliases_by_fact: dict[str, list[str]] = defaultdict(list)
    type_by_fact: dict[str, str] = {}
    index: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    rules_by_key: dict[tuple[str, str, str], str] = {}
    keys_by_alias: dict[tuple[str, str], list[Any]] = {}
    for row in rows:
        type_, natural_key, fact_id = row["type"], row["natural_key"], row["fact_id"]
        aliases_by_fact[fact_id].append(natural_key)
        type_by_fact[fact_id] = type_
        keys = match_keys(natural_key, type_, attrs_by_fact.get(fact_id), identity.get(type_))
        keys_by_alias[(type_, natural_key)] = keys
        for key in keys:
            if key.automatic:
                index[(type_, key.kind, key.value)].add(fact_id)
                rules_by_key[(type_, key.kind, key.value)] = key.rule

    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    rules: dict[str, set[str]] = defaultdict(set)

    def join(facts: Sequence[str], rule: str) -> None:
        ordered = sorted(facts)
        for other in ordered[1:]:
            ra, rb = find(ordered[0]), find(other)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
        rules[ordered[0]].add(rule)

    ambiguous_initials = 0
    for (type_, kind, value), facts in index.items():
        if kind in (INITIAL_FORM, INITIAL_INDEX) or len(facts) < 2:
            continue
        join(list(facts), rules_by_key[(type_, kind, value)])
    for (type_, kind, value), facts in index.items():
        if kind != INITIAL_FORM:
            continue
        people = {find(f) for f in index.get((type_, INITIAL_INDEX, value), ())}
        if len(people) == 1:
            join([*facts, next(iter(people))], rules_by_key[(type_, kind, value)])
        elif len(people) > 1:
            ambiguous_initials += len(facts)

    components: dict[str, list[str]] = defaultdict(list)
    for fact_id in list(parent):
        components[find(fact_id)].append(fact_id)
    component_rules: dict[str, set[str]] = defaultdict(set)
    for first, rule_set in rules.items():
        component_rules[find(first)] |= rule_set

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
        entry["rules"] = sorted(component_rules.get(root, set()))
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
        "ambiguous_initials": ambiguous_initials,
        "rules": dict(sorted(rule_counts.items())),
        "identifier_suggestions": identifier_suggestions(attrs_by_fact, type_by_fact, identity),
        "keys": keys_by_alias,
        "totals": {
            "merges": len(merges),
            "nodes_to_remove": sum(len(entry["merged"]) for entry in merges),
            "disjoint": sum(1 for entry in merges for m in entry["merged"] if m["disjoint_evidence"]),
        },
    }
