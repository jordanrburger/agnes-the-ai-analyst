from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from src.facts.match_keys import (
    INITIAL_FORM,
    INITIAL_INDEX,
    MERGE,
    RULE_MERGE,
    RULE_PERSON_INITIAL,
    RULE_PERSON_INITIAL_AMBIGUOUS,
    MatchKey,
    TypeIdentity,
    identity_from_models,
    match_keys,
)

WRITE_TIME_SWITCH = "graph_write_time_resolution"
RECONCILE_SWITCH = "graph_auto_reconcile"
RESOLVER_ACTOR = "system:graph-resolver"
MAX_AUTO_MERGES_PER_BATCH = 50
_IDENTITY_TTL_S = 60.0
_LOOKUP_KINDS_SKIPPED = frozenset({INITIAL_FORM, INITIAL_INDEX})

_identity_cache: dict[str, Any] = {"at": 0.0, "value": None}


@dataclass
class Resolution:
    fact_id: str | None = None
    rule: str | None = None
    candidates: list[tuple[str, str]] = field(default_factory=list)
    refused: str | None = None


def write_time_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(WRITE_TIME_SWITCH))


def reconcile_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(RECONCILE_SWITCH))


def ontology_models_from_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        document = row.get("document_json")
        if isinstance(document, str):
            try:
                document = json.loads(document)
            except ValueError:
                continue
        if not isinstance(document, dict):
            continue
        out.extend({"model": m} for m in document.get("semantic_model") or [] if isinstance(m, dict))
    return out


def _load_ontology_models() -> list[dict[str, Any]]:
    from src.repositories import semantic_model_repo
    from src.semantic.effective import effective_rows

    return ontology_models_from_rows(effective_rows(semantic_model_repo().list_all()))


def identity_config() -> dict[str, TypeIdentity]:
    now = time.monotonic()
    cached = _identity_cache["value"]
    if cached is not None and now - _identity_cache["at"] < _IDENTITY_TTL_S:
        return cached
    value = identity_from_models(_load_ontology_models())
    _identity_cache.update(at=now, value=value)
    return value


def clear_identity_cache() -> None:
    _identity_cache.update(at=0.0, value=None)


def write_keys(conn: Connection, type_: str, natural_key: str, keys: Sequence[MatchKey]) -> list[MatchKey]:
    added: list[MatchKey] = []
    for key in keys:
        inserted = conn.execute(
            sa.text(
                "INSERT INTO node_match_keys (type, key_kind, key_value, natural_key, rule, automatic) "
                "VALUES (:type, :kind, :value, :nk, :rule, :automatic) ON CONFLICT DO NOTHING"
            ),
            {
                "type": type_,
                "kind": key.kind,
                "value": key.value,
                "nk": natural_key,
                "rule": key.rule,
                "automatic": key.automatic,
            },
        ).rowcount
        if inserted:
            added.append(key)
    return added


def stored_keys(conn: Connection, type_: str, natural_key: str) -> list[MatchKey]:
    rows = conn.execute(
        sa.text(
            "SELECT key_kind, key_value, rule, automatic FROM node_match_keys WHERE type = :type AND natural_key = :nk"
        ),
        {"type": type_, "nk": natural_key},
    ).all()
    return [MatchKey(r[0], r[1], r[2], bool(r[3])) for r in rows]


def _siblings(conn: Connection, type_: str, kind: str, value: str, natural_key: str) -> list[str]:
    return list(
        conn.execute(
            sa.text(
                "SELECT natural_key FROM node_match_keys "
                "WHERE type = :type AND key_kind = :kind AND key_value = :value AND natural_key <> :nk AND automatic"
            ),
            {"type": type_, "kind": kind, "value": value, "nk": natural_key},
        ).scalars()
    )


def _live_facts(conn: Connection, type_: str, natural_keys: Iterable[str]) -> dict[str, str]:
    keys = sorted(set(natural_keys))
    if not keys:
        return {}
    return {
        r[0]: r[1]
        for r in conn.execute(
            sa.text("SELECT natural_key, fact_id FROM node_aliases WHERE type = :type AND natural_key = ANY(:keys)"),
            {"type": type_, "keys": keys},
        ).all()
    }


def aliases_of(conn: Connection, fact_ids: Iterable[str]) -> dict[str, list[str]]:
    ids = sorted(set(fact_ids))
    out: dict[str, list[str]] = defaultdict(list)
    if not ids:
        return out
    for nk, fid in conn.execute(
        sa.text("SELECT natural_key, fact_id FROM node_aliases WHERE fact_id = ANY(:ids) ORDER BY natural_key"),
        {"ids": ids},
    ).all():
        out[fid].append(nk)
    return out


def kept_apart(conn: Connection, type_: str, left: Iterable[str], right: Iterable[str]) -> bool:
    a = sorted(set(left))
    b = sorted(set(right))
    if not a or not b:
        return False
    return bool(
        conn.execute(
            sa.text(
                "SELECT 1 FROM graph_keep_apart WHERE type = :type AND ("
                "(natural_key_a = ANY(:a) AND natural_key_b = ANY(:b)) OR "
                "(natural_key_a = ANY(:b) AND natural_key_b = ANY(:a))) LIMIT 1"
            ),
            {"type": type_, "a": a, "b": b},
        ).first()
    )


def evidence_corpora(conn: Connection, fact_id: str) -> frozenset[str]:
    from src.facts.merge_plan import evidence_collections

    return evidence_collections(conn, [fact_id]).get(fact_id, frozenset())


def candidate_facts(conn: Connection, type_: str, natural_key: str, keys: Sequence[MatchKey]) -> dict[str, str]:
    found: dict[str, str] = {}
    lookups = [k for k in keys if k.automatic and k.kind not in _LOOKUP_KINDS_SKIPPED]
    lookups.extend(k for k in stored_keys(conn, type_, natural_key) if k.kind == MERGE)
    for key in lookups:
        siblings = _siblings(conn, type_, key.kind, key.value, natural_key)
        for fid in _live_facts(conn, type_, siblings).values():
            found.setdefault(fid, key.rule)
    for key in keys:
        if key.kind != INITIAL_FORM:
            continue
        full = _siblings(conn, type_, INITIAL_INDEX, key.value, natural_key)
        people = set(_live_facts(conn, type_, full).values())
        if len(people) == 1:
            found.setdefault(next(iter(people)), key.rule)
    return found


def resolve_new_alias(
    conn: Connection,
    *,
    type_: str,
    natural_key: str,
    keys: Sequence[MatchKey],
    incoming_corpora: Iterable[str],
) -> Resolution:
    found = candidate_facts(conn, type_, natural_key, keys)
    if not found:
        return Resolution()
    if len(found) > 1:
        return Resolution(candidates=sorted(found.items()), refused="several_candidates")
    fact_id, rule = next(iter(found.items()))
    if kept_apart(conn, type_, [natural_key], aliases_of(conn, [fact_id]).get(fact_id, [])):
        return Resolution(refused="kept_apart")
    incoming = frozenset(c for c in incoming_corpora if c)
    held = evidence_corpora(conn, fact_id)
    if not incoming or not held or not incoming <= held:
        return Resolution(candidates=[(fact_id, rule)], refused="different_collection")
    return Resolution(fact_id=fact_id, rule=rule)


def demote_ambiguous_initials(conn: Connection, type_: str, added: Sequence[MatchKey]) -> list[tuple[str, str]]:
    proposals: list[tuple[str, str]] = []
    for key in added:
        if key.kind != INITIAL_INDEX:
            continue
        people = _live_facts(conn, type_, _siblings(conn, type_, INITIAL_INDEX, key.value, ""))
        if len(set(people.values())) < 2:
            continue
        initials = conn.execute(
            sa.text(
                "UPDATE node_match_keys SET automatic = false, rule = :rule "
                "WHERE type = :type AND key_kind = :kind AND key_value = :value AND automatic RETURNING natural_key"
            ),
            {"rule": RULE_PERSON_INITIAL_AMBIGUOUS, "type": type_, "kind": INITIAL_FORM, "value": key.value},
        ).scalars()
        initial_facts = _live_facts(conn, type_, list(initials))
        for initial_fact in set(initial_facts.values()):
            for person_fact in set(people.values()):
                if person_fact != initial_fact:
                    proposals.append((initial_fact, person_fact))
    return proposals


def reconcile_groups(conn: Connection, type_: str, added: Sequence[MatchKey]) -> list[tuple[str, list[str]]]:
    groups: list[tuple[str, list[str]]] = []
    for key in added:
        if not key.automatic:
            continue
        if key.kind in _LOOKUP_KINDS_SKIPPED:
            people = set(_live_facts(conn, type_, _siblings(conn, type_, INITIAL_INDEX, key.value, "")).values())
            initials = set(_live_facts(conn, type_, _siblings(conn, type_, INITIAL_FORM, key.value, "")).values())
            if len(people) == 1 and len(people | initials) > 1:
                groups.append((RULE_PERSON_INITIAL, sorted(people | initials)))
            continue
        members = _siblings(conn, type_, key.kind, key.value, "")
        facts = sorted(set(_live_facts(conn, type_, members).values()))
        if len(facts) > 1:
            groups.append((key.rule, facts))
    return groups


def connected_groups(groups: Sequence[tuple[str, list[str]]]) -> list[tuple[str, tuple[str, ...]]]:
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for _, facts in groups:
        for other in facts[1:]:
            ra, rb = find(facts[0]), find(other)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
    rules: dict[str, set[str]] = defaultdict(set)
    members: dict[str, set[str]] = defaultdict(set)
    for rule, facts in groups:
        root = find(facts[0])
        rules[root].add(rule)
        members[root].update(facts)
    return sorted(("+".join(sorted(rules[root])), tuple(sorted(members[root]))) for root in members)


def record_merge_group(conn: Connection, type_: str, merge_id: str, canonical_id: str) -> None:
    natural_keys = aliases_of(conn, [canonical_id]).get(canonical_id, [])
    write_keys_many(conn, type_, natural_keys, MatchKey(MERGE, merge_id, RULE_MERGE))


def write_keys_many(conn: Connection, type_: str, natural_keys: Iterable[str], key: MatchKey) -> None:
    for nk in natural_keys:
        write_keys(conn, type_, nk, [key])


def drop_merge_group(conn: Connection, merge_id: str) -> None:
    conn.execute(
        sa.text("DELETE FROM node_match_keys WHERE key_kind = :kind AND key_value = :value"),
        {"kind": MERGE, "value": merge_id},
    )


def record_keep_apart(
    conn: Connection,
    type_: str,
    left: Iterable[str],
    right: Iterable[str],
    *,
    created_by: str,
    merge_log_id: str | None,
) -> int:
    written = 0
    right_keys = sorted(set(right))
    for a in sorted(set(left)):
        for b in right_keys:
            if a == b:
                continue
            lo, hi = sorted((a, b))
            written += conn.execute(
                sa.text(
                    "INSERT INTO graph_keep_apart (type, natural_key_a, natural_key_b, created_by, merge_log_id) "
                    "VALUES (:type, :a, :b, :by, :log) ON CONFLICT DO NOTHING"
                ),
                {"type": type_, "a": lo, "b": hi, "by": created_by, "log": merge_log_id},
            ).rowcount
    return written


@dataclass
class ResolutionBatch:
    identity: dict[str, TypeIdentity]
    added: dict[str, list[MatchKey]] = field(default_factory=lambda: defaultdict(list))
    touched: dict[str, set[MatchKey]] = field(default_factory=lambda: defaultdict(set))
    proposals: list[dict[str, str]] = field(default_factory=list)
    attached: Counter = field(default_factory=Counter)
    refused: Counter = field(default_factory=Counter)

    def keys_for(self, type_: str, natural_key: str, attrs: dict[str, Any] | None) -> list[MatchKey]:
        return match_keys(natural_key, type_, attrs, self.identity.get(type_))

    def record_keys(self, conn: Connection, type_: str, natural_key: str, attrs: dict[str, Any] | None) -> None:
        keys = self.keys_for(type_, natural_key, attrs)
        self.touched[type_].update(keys)
        self.added[type_].extend(write_keys(conn, type_, natural_key, keys))

    def resolve(
        self,
        conn: Connection,
        type_: str,
        natural_key: str,
        attrs: dict[str, Any] | None,
        incoming_corpora: Iterable[str],
    ) -> Resolution:
        keys = self.keys_for(type_, natural_key, attrs)
        found = resolve_new_alias(
            conn, type_=type_, natural_key=natural_key, keys=keys, incoming_corpora=incoming_corpora
        )
        self.touched[type_].update(keys)
        self.added[type_].extend(write_keys(conn, type_, natural_key, keys))
        if found.fact_id is not None:
            self.attached[found.rule or "unknown"] += 1
        elif found.refused:
            self.refused[found.refused] += 1
        return found

    def note_candidates(self, fact_id: str, natural_key: str, found: Resolution) -> None:
        for other, rule in found.candidates:
            self.proposals.append(
                {"src": fact_id, "dst": other, "natural_key": natural_key, "reason": f"{rule}:{found.refused}"}
            )


def batch_for_ingest() -> ResolutionBatch | None:
    if not write_time_enabled():
        return None
    return ResolutionBatch(identity=identity_config())


def attach_alias(conn: Connection, found: Resolution, type_: str, natural_key: str) -> dict[str, Any]:
    conn.execute(
        sa.text(
            "INSERT INTO node_aliases (fact_id, type, natural_key) VALUES (:fid, :type, :nk) "
            "ON CONFLICT (type, natural_key) DO UPDATE SET fact_id = EXCLUDED.fact_id"
        ),
        {"fid": found.fact_id, "type": type_, "nk": natural_key},
    )
    return {
        "fact_id": found.fact_id,
        "type": type_,
        "created": False,
        "error": None,
        "reattached": None,
        "attached_by": found.rule,
    }


def _propose(
    graph: Any, src: str, dst: str, reason: str, already_proposed: set, review_items: list[dict[str, Any]]
) -> bool:
    from src.repositories.graph_pg import EdgeEndpointMissing

    pair = frozenset((src, dst))
    if src == dst or pair in already_proposed:
        return False
    already_proposed.add(pair)
    try:
        edge_id = graph.create_edge(src=src, type="possible_duplicate_of", dst=dst)
    except EdgeEndpointMissing:
        return False
    review_items.append(
        {"type": "possible_duplicate_of", "edge_id": edge_id, "src": src, "dst": dst, "auto": True, "reason": reason}
    )
    return True


def _nested(held: frozenset[str], incoming: frozenset[str]) -> bool:
    return bool(held) and bool(incoming) and (held <= incoming or incoming <= held)


def _reconcile_entries(engine: Any, batch: ResolutionBatch, proposals: list[dict[str, str]]) -> list[dict[str, Any]]:
    from src.facts.merge_plan import evidence_collections

    entries: list[dict[str, Any]] = []
    with engine.connect() as conn:
        for type_, touched in batch.touched.items():
            ordered = sorted(touched, key=lambda k: (k.kind, k.value))
            for rule, group in connected_groups(reconcile_groups(conn, type_, ordered)):
                aliases = aliases_of(conn, group)
                collections = evidence_collections(conn, list(group))
                canonical = max(group, key=lambda f: (len(aliases.get(f, [])), f))
                clash = any(
                    kept_apart(conn, type_, aliases.get(a, []), aliases.get(b, []))
                    for i, a in enumerate(group)
                    for b in group[i + 1 :]
                )
                for other in group:
                    if other == canonical:
                        continue
                    held = collections.get(canonical, frozenset())
                    if clash or not _nested(held, collections.get(other, frozenset())):
                        reason = "kept_apart" if clash else "different_collection"
                        proposals.append({"src": other, "dst": canonical, "reason": f"{rule}:{reason}"})
                        continue
                    entries.append({"canonical_id": canonical, "merged_id": other, "rule": rule})
    return entries


def _apply_reconcile(entries: list[dict[str, Any]], proposals: list[dict[str, str]]) -> tuple[dict[str, int], int]:
    from src.repositories import graph_merge_repo

    for entry in entries[MAX_AUTO_MERGES_PER_BATCH:]:
        proposals.append(
            {"src": entry["merged_id"], "dst": entry["canonical_id"], "reason": f"{entry['rule']}:over_cap"}
        )
    by_rule: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries[:MAX_AUTO_MERGES_PER_BATCH]:
        by_rule[entry["rule"]].append({"canonical_id": entry["canonical_id"], "merged_id": entry["merged_id"]})
    merged: dict[str, int] = {}
    refused = 0
    merge_repo = graph_merge_repo()
    for rule, rule_entries in sorted(by_rule.items()):
        outcome = merge_repo.apply_merges(
            rule_entries, applied_by=f"{RESOLVER_ACTOR}:{rule}", dry_run=False, rebuild_stats=False
        )
        merged[rule] = outcome["totals"]["merged"]
        for row in outcome["results"]:
            if row["status"] == "refused":
                refused += 1
                proposals.append(
                    {"src": row["merged_id"], "dst": row["canonical_id"], "reason": f"{rule}:{row['reason']}"}
                )
    if by_rule:
        merge_repo.rebuild_pending_stats()
    return merged, refused


def finish_batch(
    graph: Any, batch: ResolutionBatch, *, already_proposed: set, review_items: list[dict[str, Any]]
) -> dict[str, Any]:
    proposals: list[dict[str, str]] = list(batch.proposals)
    with graph._engine.begin() as conn:
        for type_, added in batch.added.items():
            for src, dst in demote_ambiguous_initials(conn, type_, added):
                proposals.append({"src": src, "dst": dst, "reason": RULE_PERSON_INITIAL_AMBIGUOUS})
    merged: dict[str, int] = {}
    refused = 0
    entries: list[dict[str, Any]] = []
    if reconcile_enabled():
        entries = _reconcile_entries(graph._engine, batch, proposals)
        merged, refused = _apply_reconcile(entries, proposals)
    proposed = sum(_propose(graph, p["src"], p["dst"], p["reason"], already_proposed, review_items) for p in proposals)
    return {
        "attached": dict(batch.attached),
        "not_attached": dict(batch.refused),
        "merged": merged,
        "merges_refused": refused,
        "merges_over_cap": max(0, len(entries) - MAX_AUTO_MERGES_PER_BATCH),
        "proposed": proposed,
    }


def evidence_corpora_of(evidence: Sequence[Any], resolve_doc: Any, file_row: Any, conn: Connection) -> list[str]:
    out: list[str] = []
    for ev in evidence:
        file_id = resolve_doc(ev.get("doc_id"), conn) if isinstance(ev, dict) else None
        frow = file_row(file_id) if file_id else None
        if frow and frow.get("corpus_id"):
            out.append(frow["corpus_id"])
    return out
