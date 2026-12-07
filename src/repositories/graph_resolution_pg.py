from __future__ import annotations

import json
import secrets
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from src.facts.match_keys import (
    INITIAL_FORM,
    INITIAL_INDEX,
    MERGE,
    RULE_ALIAS,
    RULE_IDENTIFIER_SUFFIX,
    RULE_MERGE,
    RULE_PERSON_INITIAL,
    RULE_PERSON_INITIAL_AMBIGUOUS,
    RULE_PERSON_ORDER,
    RULE_QUALIFIER,
    RULE_STRICT,
    RULE_TYPE_WORD,
    RULE_WORD_ORDER,
    MatchKey,
    TypeIdentity,
    held_identifier_values,
    identifiers_clash,
    identity_from_models,
    match_keys,
)
from src.sharepoint_access.scope import merges_cross_collections

WRITE_TIME_SWITCH = "graph_write_time_resolution"
RECONCILE_SWITCH = "graph_auto_reconcile"
WORD_ORDER_SWITCH = "graph_word_order_key"
RESOLVER_ACTOR = "system:graph-resolver"
MAX_AUTO_MERGES_PER_BATCH = 50
_IDENTITY_TTL_S = 60.0
_NODE_TYPE_SOURCE = "ontology_node_type:"
_LOOKUP_KINDS_SKIPPED = frozenset({INITIAL_FORM, INITIAL_INDEX})

_SOURCED = "EXISTS (SELECT 1 FROM node_match_key_sources s WHERE s.type = k.type AND s.natural_key = k.natural_key)"

_identity_cache: dict[str, Any] = {"at": 0.0, "value": None}
_vocabulary_cache: dict[str, Any] = {"at": 0.0, "value": None}


@dataclass(frozen=True)
class OntologyVocabulary:
    node_types: tuple[str, ...] = ()
    person_types: frozenset[str] = frozenset()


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


def word_order_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(WORD_ORDER_SWITCH))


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


def vocabulary_from_models(models: Sequence[Mapping[str, Any]]) -> OntologyVocabulary:
    names: list[str] = []
    for entry in models:
        model = entry.get("model") if isinstance(entry.get("model"), Mapping) else entry
        for dataset in (model or {}).get("datasets") or []:
            if not isinstance(dataset, Mapping) or not str(dataset.get("source") or "").startswith(_NODE_TYPE_SOURCE):
                continue
            name = str(dataset.get("name") or "")
            if name and name not in names:
                names.append(name)
    person = frozenset(t for t, identity in identity_from_models(models).items() if identity.person_names)
    return OntologyVocabulary(tuple(names), person)


def ontology_vocabulary() -> OntologyVocabulary:
    now = time.monotonic()
    cached = _vocabulary_cache["value"]
    if cached is not None and now - _vocabulary_cache["at"] < _IDENTITY_TTL_S:
        return cached
    value = vocabulary_from_models(_load_ontology_models())
    _vocabulary_cache.update(at=now, value=value)
    return value


def clear_identity_cache() -> None:
    _identity_cache.update(at=0.0, value=None)
    _vocabulary_cache.update(at=0.0, value=None)


def add_sources(conn: Connection, type_: str, natural_key: str, file_ids: Iterable[str]) -> None:
    for file_id in sorted({f for f in file_ids if f}):
        conn.execute(
            sa.text(
                "INSERT INTO node_match_key_sources (type, natural_key, corpus_file_id) "
                "SELECT :type, :nk, id FROM corpus_files WHERE id = :fid ON CONFLICT DO NOTHING"
            ),
            {"type": type_, "nk": natural_key, "fid": file_id},
        )


def copy_alias_sources(conn: Connection, type_: str, natural_keys: Iterable[str]) -> None:
    keys = sorted(set(natural_keys))
    if keys:
        conn.execute(
            sa.text(
                "INSERT INTO node_match_key_sources (type, natural_key, corpus_file_id) "
                "SELECT DISTINCT type, natural_key, corpus_file_id FROM node_alias_file_sources "
                "WHERE type = :type AND natural_key = ANY(:keys) ON CONFLICT DO NOTHING"
            ),
            {"type": type_, "keys": keys},
        )


def write_keys(
    conn: Connection,
    type_: str,
    natural_key: str,
    keys: Sequence[MatchKey],
    file_ids: Iterable[str] = (),
    collections: Sequence[str] | None = None,
) -> list[MatchKey]:
    add_sources(conn, type_, natural_key, file_ids)
    if not _has_source(conn, type_, natural_key):
        return []
    added: list[MatchKey] = []
    for key in keys:
        inserted = conn.execute(
            sa.text(
                "INSERT INTO node_match_keys (type, key_kind, key_value, natural_key, rule, automatic, collections) "
                "VALUES (:type, :kind, :value, :nk, :rule, :automatic, :collections) ON CONFLICT DO NOTHING"
            ),
            {
                "type": type_,
                "kind": key.kind,
                "value": key.value,
                "nk": natural_key,
                "rule": key.rule,
                "automatic": key.automatic,
                "collections": list(collections) if collections is not None else None,
            },
        ).rowcount
        if inserted:
            added.append(key)
    return added


def rebuild_keys(conn: Connection, type_: str, natural_key: str, keys: Sequence[MatchKey]) -> list[MatchKey]:
    conn.execute(
        sa.text("DELETE FROM node_match_keys WHERE type = :type AND natural_key = :nk AND key_kind <> :merge"),
        {"type": type_, "nk": natural_key, "merge": MERGE},
    )
    return write_keys(conn, type_, natural_key, keys)


def stored_key_names(conn: Connection) -> set[tuple[str, str]]:
    rows = conn.execute(
        sa.text("SELECT DISTINCT type, natural_key FROM node_match_keys WHERE key_kind <> :merge"), {"merge": MERGE}
    )
    return {(type_, natural_key) for type_, natural_key in rows}


def count_keys(conn: Connection, kind: str) -> int:
    return conn.execute(
        sa.text("SELECT count(*) FROM node_match_keys WHERE key_kind = :kind"), {"kind": kind}
    ).scalar_one()


def source_claim_attrs(conn: Connection, type_: str, natural_key: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        sa.text(
            "SELECT c.attrs FROM claims c "
            "JOIN node_aliases a ON a.fact_id = c.fact_id "
            "JOIN node_match_key_sources s ON s.type = a.type AND s.natural_key = a.natural_key "
            "AND s.corpus_file_id = c.corpus_file_id "
            "WHERE a.type = :type AND a.natural_key = :nk AND c.attrs IS NOT NULL ORDER BY c.id"
        ),
        {"type": type_, "nk": natural_key},
    )
    out: list[dict[str, Any]] = []
    for (attrs,) in rows:
        if isinstance(attrs, str):
            try:
                attrs = json.loads(attrs)
            except ValueError:
                continue
        if isinstance(attrs, dict):
            out.append(attrs)
    return out


def _has_source(conn: Connection, type_: str, natural_key: str) -> bool:
    return bool(
        conn.execute(
            sa.text("SELECT 1 FROM node_match_key_sources WHERE type = :type AND natural_key = :nk LIMIT 1"),
            {"type": type_, "nk": natural_key},
        ).first()
    )


def merge_scopes(conn: Connection, type_: str, natural_key: str) -> dict[str, frozenset[str]]:
    rows = conn.execute(
        sa.text(
            "SELECT key_value, collections FROM node_match_keys k "
            f"WHERE type = :type AND natural_key = :nk AND key_kind = :kind AND {_SOURCED}"
        ),
        {"type": type_, "nk": natural_key, "kind": MERGE},
    ).all()
    return {r[0]: frozenset(r[1] or ()) for r in rows}


def _siblings(conn: Connection, type_: str, kind: str, value: str, natural_key: str) -> list[str]:
    return list(
        conn.execute(
            sa.text(
                "SELECT natural_key FROM node_match_keys k "
                "WHERE type = :type AND key_kind = :kind AND key_value = :value AND natural_key <> :nk AND automatic "
                f"AND {_SOURCED}"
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
                "SELECT 1 FROM graph_keep_apart x JOIN graph_keep_apart y "
                "ON y.apart_id = x.apart_id AND y.side <> x.side "
                "WHERE x.type = :type AND x.natural_key = ANY(:a) AND y.natural_key = ANY(:b) LIMIT 1"
            ),
            {"type": type_, "a": a, "b": b},
        ).first()
    )


def evidence_corpora(conn: Connection, fact_id: str) -> frozenset[str]:
    from src.facts.merge_plan import evidence_collections

    return evidence_collections(conn, [fact_id]).get(fact_id, frozenset())


def candidate_facts(
    conn: Connection, type_: str, natural_key: str, keys: Sequence[MatchKey]
) -> dict[str, tuple[str, frozenset[str]]]:
    found: dict[str, tuple[str, frozenset[str]]] = {}
    for key in keys:
        if not key.automatic or key.kind in _LOOKUP_KINDS_SKIPPED:
            continue
        for fid in _live_facts(conn, type_, _siblings(conn, type_, key.kind, key.value, natural_key)).values():
            found.setdefault(fid, (key.rule, frozenset()))
    for merge_id, scope in merge_scopes(conn, type_, natural_key).items():
        for fid in _live_facts(conn, type_, _siblings(conn, type_, MERGE, merge_id, natural_key)).values():
            rule, earlier = found.get(fid, (RULE_MERGE, frozenset()))
            found[fid] = (rule, earlier | scope)
    for key in keys:
        if key.kind != INITIAL_FORM:
            continue
        people = set(_live_facts(conn, type_, _siblings(conn, type_, INITIAL_INDEX, key.value, natural_key)).values())
        if len(people) == 1:
            found.setdefault(next(iter(people)), (key.rule, frozenset()))
    return found


def held_identifiers(
    conn: Connection, fact_ids: Iterable[str], attrs: Iterable[str]
) -> dict[str, dict[str, frozenset[str]]]:
    names = sorted(set(attrs))
    ids = sorted(set(fact_ids))
    if not names or not ids:
        return {}
    held: dict[str, dict[str, frozenset[str]]] = defaultdict(dict)
    for fact_id, claim_attrs in conn.execute(
        sa.text("SELECT fact_id, attrs FROM claims WHERE fact_id = ANY(:ids) AND attrs ?| CAST(:names AS TEXT[])"),
        {"ids": ids, "names": names},
    ).all():
        decoded = json.loads(claim_attrs) if isinstance(claim_attrs, str) else claim_attrs or {}
        for name, values in held_identifier_values(decoded, names).items():
            held[fact_id][name] = held[fact_id].get(name, frozenset()) | values
    return dict(held)


def _held_identifiers(conn: Connection, fact_id: str, attrs: Iterable[str]) -> dict[str, frozenset[str]]:
    return held_identifiers(conn, [fact_id], attrs).get(fact_id, {})


def identifiers_conflict(
    conn: Connection, fact_id: str, identity: TypeIdentity | None, attrs: dict[str, Any] | None
) -> bool:
    if identity is None or not identity.identifiers or not attrs:
        return False
    incoming = held_identifier_values(attrs, identity.identifiers)
    if not incoming:
        return False
    return identifiers_clash(incoming, _held_identifiers(conn, fact_id, incoming))


def _lock_fact(conn: Connection, fact_id: str) -> bool:
    return bool(conn.execute(sa.text("SELECT 1 FROM nodes WHERE id = :id FOR SHARE"), {"id": fact_id}).first())


def resolve_new_alias(
    conn: Connection,
    *,
    type_: str,
    natural_key: str,
    keys: Sequence[MatchKey],
    incoming_corpora: Iterable[str],
    identity: TypeIdentity | None = None,
    attrs: dict[str, Any] | None = None,
) -> Resolution:
    found = candidate_facts(conn, type_, natural_key, keys)
    if not found:
        return Resolution()
    if len(found) > 1:
        return Resolution(candidates=sorted((f, r) for f, (r, _) in found.items()), refused="several_candidates")
    fact_id, (rule, scope) = next(iter(found.items()))
    if not _lock_fact(conn, fact_id):
        return Resolution(refused="candidate_gone")
    if kept_apart(conn, type_, [natural_key], aliases_of(conn, [fact_id]).get(fact_id, [])):
        return Resolution(refused="kept_apart")
    if identifiers_conflict(conn, fact_id, identity, attrs):
        return Resolution(candidates=[(fact_id, rule)], refused="identifier_conflict")
    incoming = frozenset(c for c in incoming_corpora if c)
    held = evidence_corpora(conn, fact_id)
    if not incoming or not held or not (merges_cross_collections() or incoming <= held | scope):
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


def record_merge_group(
    conn: Connection, type_: str, merge_id: str, canonical_id: str, collections: Iterable[str]
) -> None:
    natural_keys = aliases_of(conn, [canonical_id]).get(canonical_id, [])
    copy_alias_sources(conn, type_, natural_keys)
    scope = sorted(set(collections))
    for nk in natural_keys:
        write_keys(conn, type_, nk, [MatchKey(MERGE, merge_id, RULE_MERGE)], collections=scope)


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
    sides = (sorted(set(left)), sorted(set(right) - set(left)))
    if not sides[0] or not sides[1]:
        return 0
    apart_id = "ka_" + secrets.token_hex(8)
    written = 0
    for side, keys in enumerate(sides):
        for nk in keys:
            written += conn.execute(
                sa.text(
                    "INSERT INTO graph_keep_apart (apart_id, side, type, natural_key, created_by, merge_log_id) "
                    "VALUES (:id, :side, :type, :nk, :by, :log) ON CONFLICT DO NOTHING"
                ),
                {"id": apart_id, "side": side, "type": type_, "nk": nk, "by": created_by, "log": merge_log_id},
            ).rowcount
    return written


def purge_keep_apart(conn: Connection) -> int:
    statement = sa.text(
        "DELETE FROM graph_keep_apart g WHERE NOT EXISTS ("
        "  SELECT 1 FROM node_aliases a WHERE a.type = g.type AND a.natural_key = g.natural_key"
        ") AND NOT EXISTS ("
        "  SELECT 1 FROM node_match_key_sources s WHERE s.type = g.type AND s.natural_key = g.natural_key"
        ") RETURNING apart_id"
    )
    dropped = list(conn.execute(statement).scalars())
    if dropped:
        conn.execute(
            sa.text(
                "DELETE FROM graph_keep_apart g WHERE g.apart_id = ANY(:ids) AND NOT EXISTS ("
                "  SELECT 1 FROM graph_keep_apart o WHERE o.apart_id = g.apart_id AND o.side <> g.side"
                ")"
            ),
            {"ids": sorted(set(dropped))},
        )
    return len(dropped)


def backfill_merge_groups(conn: Connection) -> int:
    from src.facts.merge_plan import evidence_collections

    rows = conn.execute(
        sa.text(
            "SELECT a.fact_id, MIN(a.type) FROM node_aliases a GROUP BY a.fact_id HAVING COUNT(*) > 1 "
            "AND NOT EXISTS (SELECT 1 FROM node_match_keys k WHERE k.key_kind = :kind "
            "AND k.type = MIN(a.type) AND k.natural_key = ANY(array_agg(a.natural_key))) ORDER BY a.fact_id"
        ),
        {"kind": MERGE},
    ).all()
    collections = evidence_collections(conn, [fact_id for fact_id, _ in rows])
    for fact_id, type_ in rows:
        record_merge_group(conn, type_, f"pre_{fact_id}", fact_id, collections.get(fact_id, frozenset()))
    return len(rows)


@dataclass
class ResolutionBatch:
    identity: dict[str, TypeIdentity]
    attach: bool = True
    word_order: bool = False
    added: dict[str, list[MatchKey]] = field(default_factory=lambda: defaultdict(list))
    touched: dict[str, set[MatchKey]] = field(default_factory=lambda: defaultdict(set))
    proposals: list[dict[str, str]] = field(default_factory=list)
    pending: list[tuple[str, str, list[MatchKey], list[str]]] = field(default_factory=list)
    accepted: set[tuple[str, str, str]] = field(default_factory=set)
    attached_aliases: list[tuple[str, str, str]] = field(default_factory=list)
    attached: Counter = field(default_factory=Counter)
    refused: Counter = field(default_factory=Counter)
    related: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def keys_for(self, type_: str, natural_key: str, attrs: dict[str, Any] | None) -> list[MatchKey]:
        return match_keys(natural_key, type_, attrs, self.identity.get(type_), word_order=self.word_order)

    def record_keys(
        self,
        conn: Connection,
        type_: str,
        natural_key: str,
        attrs: dict[str, Any] | None,
        incoming: Iterable[tuple[str, str]] = (),
    ) -> None:
        self.pending.append((type_, natural_key, self.keys_for(type_, natural_key, attrs), [f for _, f in incoming]))

    def _held_by_related(self, conn: Connection, natural_key: str, fact_id: str) -> bool:
        related = self.related.get(natural_key)
        return bool(related) and bool(
            conn.execute(
                sa.text("SELECT 1 FROM node_aliases WHERE fact_id = :fid AND natural_key = ANY(:nks) LIMIT 1"),
                {"fid": fact_id, "nks": sorted(related)},
            ).first()
        )

    def resolve(
        self,
        conn: Connection,
        type_: str,
        natural_key: str,
        attrs: dict[str, Any] | None,
        incoming: Iterable[tuple[str, str]],
    ) -> Resolution:
        incoming = list(incoming)
        keys = self.keys_for(type_, natural_key, attrs)
        found = Resolution()
        if self.attach:
            found = resolve_new_alias(
                conn,
                type_=type_,
                natural_key=natural_key,
                keys=keys,
                incoming_corpora=[c for c, _ in incoming],
                identity=self.identity.get(type_),
                attrs=attrs,
            )
            if found.fact_id and self._held_by_related(conn, natural_key, found.fact_id):
                found = Resolution(refused="related")
        self.pending.append((type_, natural_key, keys, [f for _, f in incoming]))
        if found.fact_id is not None:
            self.attached[found.rule or "unknown"] += 1
            self.attached_aliases.append((type_, natural_key, found.fact_id))
        elif found.refused:
            self.refused[found.refused] += 1
        return found

    def accept(self, type_: str, natural_key: str, file_id: str | None) -> None:
        if file_id:
            self.accepted.add((type_, natural_key, file_id))

    def flush(self, conn: Connection) -> None:
        pending, self.pending = self.pending, []
        row_accepted, self.accepted = self.accepted, set()
        for type_, natural_key, keys, file_ids in pending:
            accepted = sorted({f for f in file_ids if (type_, natural_key, f) in row_accepted})
            if not accepted:
                continue
            self.touched[type_].update(keys)
            self.added[type_].extend(write_keys(conn, type_, natural_key, keys, accepted))

    def note_candidates(self, fact_id: str, natural_key: str, found: Resolution) -> None:
        for other, rule in found.candidates:
            self.proposals.append(
                {"src": fact_id, "dst": other, "natural_key": natural_key, "reason": f"{rule}:{found.refused}"}
            )


def _drop_unsupported_attaches(conn: Connection, attached: Sequence[tuple[str, str, str]]) -> int:
    dropped = 0
    for type_, natural_key, fact_id in attached:
        dropped += conn.execute(
            sa.text(
                "DELETE FROM node_aliases a WHERE a.type = :type AND a.natural_key = :nk AND a.fact_id = :fid "
                "AND NOT EXISTS (SELECT 1 FROM node_alias_file_sources s "
                "WHERE s.type = a.type AND s.natural_key = a.natural_key)"
            ),
            {"type": type_, "nk": natural_key, "fid": fact_id},
        ).rowcount
    return dropped


def flush(batch: ResolutionBatch | None, conn: Connection) -> None:
    if batch is not None:
        batch.flush(conn)


def accept(batch: ResolutionBatch | None, type_: str, natural_key: str, file_id: str | None) -> None:
    if batch is not None:
        batch.accept(type_, natural_key, file_id)


def batch_for_ingest(edges: Iterable[Mapping[str, Any]] = ()) -> ResolutionBatch | None:
    attach = write_time_enabled()
    if not attach and not reconcile_enabled():
        return None
    batch = ResolutionBatch(identity=identity_config(), attach=attach, word_order=word_order_enabled())
    for edge in edges:
        src, dst = edge.get("src"), edge.get("dst")
        if isinstance(src, str) and isinstance(dst, str) and src and dst and src != dst:
            batch.related[src].add(dst)
            batch.related[dst].add(src)
    return batch


def attach_alias(conn: Connection, found: Resolution, type_: str, natural_key: str) -> dict[str, Any]:
    owner = conn.execute(
        sa.text(
            "INSERT INTO node_aliases (fact_id, type, natural_key) VALUES (:fid, :type, :nk) "
            "ON CONFLICT (type, natural_key) DO NOTHING RETURNING fact_id"
        ),
        {"fid": found.fact_id, "type": type_, "nk": natural_key},
    ).scalar()
    attached = owner is not None
    if not attached:
        owner = conn.execute(
            sa.text("SELECT fact_id FROM node_aliases WHERE type = :type AND natural_key = :nk"),
            {"type": type_, "nk": natural_key},
        ).scalar()
    return {
        "fact_id": owner,
        "type": type_,
        "created": False,
        "error": None,
        "reattached": None,
        "attached_by": found.rule if attached else None,
    }


def _propose(
    graph: Any, src: str, dst: str, reason: str, already_proposed: set, review_items: list[dict[str, Any]]
) -> bool:
    from src.repositories.graph_pg import EdgeEndpointMissing

    pair = frozenset((src, dst))
    if src == dst or pair in already_proposed:
        return False
    already_proposed.add(pair)
    with graph._engine.connect() as conn:
        exists = conn.execute(
            sa.text(
                "SELECT 1 FROM edges WHERE type = 'possible_duplicate_of' AND "
                "((src = :a AND dst = :b) OR (src = :b AND dst = :a)) LIMIT 1"
            ),
            {"a": src, "b": dst},
        ).first()
    if exists:
        return False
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


_NAME_RULES = frozenset(
    {
        RULE_STRICT,
        RULE_TYPE_WORD,
        RULE_IDENTIFIER_SUFFIX,
        RULE_ALIAS,
        RULE_QUALIFIER,
        RULE_WORD_ORDER,
        RULE_PERSON_ORDER,
        RULE_PERSON_INITIAL,
        RULE_MERGE,
    }
)


def _name_attrs(type_: str, rule: str) -> list[str]:
    if not _NAME_RULES & set(rule.split("+")):
        return []
    identity = identity_config().get(type_) or TypeIdentity()
    return sorted({"name"} | identity.aliases | identity.person_names)


def _rank(aliases: dict[str, list[str]], fact_id: str) -> tuple[int, list[str], str]:
    names = aliases.get(fact_id, [])
    return (-len(names), names[:1], fact_id)


def _first_name(aliases: dict[str, list[str]], item: tuple[str, Sequence[str]]) -> str:
    return min(n for f in item[1] for n in aliases.get(f) or [f])


def _components_clash(
    left: Sequence[str], right: Sequence[str], identifiers: Mapping[str, Mapping[str, frozenset[str]]]
) -> bool:
    return any(identifiers_clash(identifiers.get(a, {}), identifiers.get(b, {})) for a in left for b in right)


def _merge_components(
    members: Sequence[str],
    apart: set[frozenset[str]],
    collections: dict[str, frozenset[str]],
    crosses: bool,
    identifiers: Mapping[str, Mapping[str, frozenset[str]]] | None = None,
) -> list[list[str]]:
    held = identifiers or {}

    def compatible(a: str, b: str) -> bool:
        if frozenset((a, b)) in apart or identifiers_clash(held.get(a, {}), held.get(b, {})):
            return False
        return crosses or _nested(collections.get(a, frozenset()), collections.get(b, frozenset()))

    rank = {member: i for i, member in enumerate(members)}
    components: list[list[str]] = []
    for member in sorted(members, key=lambda m: (not held.get(m), rank[m])):
        fits = [c for c in components if all(compatible(member, other) for other in c)]
        if len(fits) > 1 and any(_components_clash(a, b, held) for i, a in enumerate(fits) for b in fits[i + 1 :]):
            components.append([member])
        elif fits:
            fits[0].append(member)
        else:
            components.append([member])
    return sorted((sorted(c, key=rank.__getitem__) for c in components), key=lambda c: rank[c[0]])


def related_pairs(conn: Connection, fact_ids: Sequence[str]) -> set[frozenset[str]]:
    from src.repositories.graph_merge_pg import PROPOSAL_EDGE_TYPE

    if len(fact_ids) < 2:
        return set()
    rows = conn.execute(
        sa.text("SELECT src, dst FROM edges WHERE src = ANY(:ids) AND dst = ANY(:ids) AND type <> :proposal"),
        {"ids": list(fact_ids), "proposal": PROPOSAL_EDGE_TYPE},
    ).all()
    return {frozenset((src, dst)) for src, dst in rows if src != dst}


def _split_reason(
    left: Sequence[str],
    right: Sequence[str],
    apart: set[frozenset[str]],
    identifiers: Mapping[str, Mapping[str, frozenset[str]]],
    collections: dict[str, frozenset[str]],
    crosses: bool,
    related: set[frozenset[str]] | None = None,
) -> str:
    if any(frozenset((a, b)) in apart for a in left for b in right):
        return "kept_apart"
    if any(frozenset((a, b)) in (related or set()) for a in left for b in right):
        return "related"
    if _components_clash(left, right, identifiers):
        return "identifier_conflict"
    nested = all(_nested(collections.get(a, frozenset()), collections.get(b, frozenset())) for a in left for b in right)
    return "several_candidates" if crosses or nested else "different_collection"


def _reconcile_entries(engine: Any, batch: ResolutionBatch, proposals: list[dict[str, str]]) -> list[dict[str, Any]]:
    from src.facts.merge_plan import evidence_collections

    entries: list[dict[str, Any]] = []
    crosses = merges_cross_collections()
    with engine.connect() as conn:
        for type_, touched in batch.touched.items():
            ordered = sorted(touched, key=lambda k: (k.kind, k.value))
            groups = connected_groups(reconcile_groups(conn, type_, ordered))
            facts = [f for _, group in groups for f in group]
            aliases = aliases_of(conn, facts)
            collections = evidence_collections(conn, facts)
            identity = batch.identity.get(type_)
            held = held_identifiers(conn, facts, identity.identifiers) if identity else {}
            for rule, group in sorted(groups, key=partial(_first_name, aliases)):
                members = sorted(group, key=partial(_rank, aliases))
                apart = {
                    frozenset((a, b))
                    for i, a in enumerate(members)
                    for b in members[i + 1 :]
                    if kept_apart(conn, type_, aliases.get(a, []), aliases.get(b, []))
                }
                related = related_pairs(conn, members)
                components = _merge_components(members, apart | related, collections, crosses, held)
                keep = _name_attrs(type_, rule)
                for component in components:
                    for other in component[1:]:
                        entries.append(
                            {
                                "canonical_id": component[0],
                                "merged_id": other,
                                "rule": rule,
                                "allow_disjoint": crosses,
                                "keep_canonical_attr_keys": keep,
                                "respect_keep_apart": True,
                                "require_nested_collections": not crosses,
                            }
                        )
                for i, left in enumerate(components):
                    for right in components[i + 1 :]:
                        reason = _split_reason(left, right, apart, held, collections, crosses, related)
                        proposals.append({"src": right[0], "dst": left[0], "reason": f"{rule}:{reason}"})
    return entries


def _apply_reconcile(entries: list[dict[str, Any]], proposals: list[dict[str, str]]) -> tuple[dict[str, int], int]:
    from src.repositories import graph_merge_repo

    for entry in entries[MAX_AUTO_MERGES_PER_BATCH:]:
        proposals.append(
            {"src": entry["merged_id"], "dst": entry["canonical_id"], "reason": f"{entry['rule']}:over_cap"}
        )
    by_rule: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries[:MAX_AUTO_MERGES_PER_BATCH]:
        by_rule[entry["rule"]].append(
            {
                "canonical_id": entry["canonical_id"],
                "merged_id": entry["merged_id"],
                "allow_disjoint": entry["allow_disjoint"],
                "keep_canonical_attr_keys": entry["keep_canonical_attr_keys"],
                "respect_keep_apart": entry["respect_keep_apart"],
                "require_nested_collections": entry["require_nested_collections"],
            }
        )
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
        batch.flush(conn)
        unsupported = _drop_unsupported_attaches(conn, batch.attached_aliases)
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
        "attaches_dropped": unsupported,
        "proposed": proposed,
    }


def evidence_corpora_of(
    evidence: Sequence[Any], resolve_doc: Any, file_row: Any, conn: Connection
) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for ev in evidence:
        file_id = resolve_doc(ev.get("doc_id"), conn) if isinstance(ev, dict) else None
        frow = file_row(file_id) if file_id else None
        if frow and frow.get("corpus_id"):
            out.append((frow["corpus_id"], file_id))
    return out
