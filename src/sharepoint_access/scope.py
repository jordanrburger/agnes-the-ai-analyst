from __future__ import annotations

import dataclasses
import functools
import inspect
import logging
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, ClassVar

import sqlalchemy as sa

from app.auth.human_caller import HumanCaller, resolve_human_caller
from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal
from src.sharepoint_access import read_model
from src.sharepoint_access.predicate import (
    NO_SETS,
    ReadableSets,
    bound_file_count_sql,
    bound_file_exists_sql,
    bound_file_ids_sql,
    collection_has_bound_file_sql,
)
from src.source_anchors import (
    CORE_EDGE_TYPES,
    NO_ANCHORS,
    SOURCE_NODE_KEY_PATTERN,
    AnchorReads,
    SourceAnchorGate,
    is_anchor_collection,
    not_anchor_sql,
    without_anchor_collections,
)

logger = logging.getLogger(__name__)

MAX_FILE_ID_ARRAY = 100_000
SUPERSET_MAX_CLAIMS = 50_000
FILTER_NARROWING_MIN_NODES = 10_000
FILTER_NARROWING_MIN_CLAIMS = 1_000
FOLDER_COUNT_KEYS = ("files_seen", "files_indexed", "files_unchanged", "files_failed", "files_removed")
SEARCH_WORK_MEM = "16MB"
_RAISE_WORK_MEM = sa.text(
    "SELECT set_config('work_mem', :rs_work_mem, true) "
    "WHERE pg_size_bytes(current_setting('work_mem')) < pg_size_bytes(:rs_work_mem)"
)


_UNKNOWN = object()
_CORE_EDGE_TYPE_NAMES = frozenset(edge_type for _, edge_type, _ in CORE_EDGE_TYPES)
_LACKS_EDGE_COLLECTION = sa.text(
    "SELECT NOT EXISTS (SELECT 1 FROM graph_collection_stats) OR EXISTS (SELECT 1 FROM graph_collection_stats"
    f" WHERE edges_count > 0 AND NOT (corpus_id = ANY(:rs_readable)) AND {not_anchor_sql('corpus_id')})"
)

_TYPE_NODES_UP_TO = sa.text("SELECT COUNT(*) FROM (SELECT 1 FROM nodes WHERE type = :type LIMIT :cap) capped")
_READABLE_CLAIMS = sa.text(
    "SELECT CASE WHEN EXISTS (SELECT 1 FROM graph_collection_stats) THEN"
    " COALESCE(SUM(claims_count) FILTER (WHERE corpus_id = ANY(:rs_readable)), 0) END FROM graph_collection_stats"
)
_CLAIMS_PER_FILE = sa.text(
    "SELECT CAST(SUM(claims_count) AS FLOAT) / NULLIF(SUM(documents_with_claims), 0)"
    " FROM graph_collection_stats WHERE corpus_id = ANY(:rs_readable)"
)
_UNBOUND_FILE_COUNT = sa.text(
    "SELECT COUNT(*) FROM corpus_files f WHERE f.corpus_id = ANY(:rs_readable) AND f.sp_origin <> 'sharepoint'"
)


@dataclass(frozen=True)
class Sql:
    text: str
    params: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.text


_TRUE = Sql("TRUE")


def raise_search_work_mem(conn: Any) -> None:
    conn.execute(_RAISE_WORK_MEM, {"rs_work_mem": SEARCH_WORK_MEM})


def merge_params(*parts: Sql) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for part in parts:
        merged.update(part.params)
    return merged


_WITHHELD_FACT_IDS = (
    "SELECT co.subject_id FROM corrections co WHERE co.subject_kind = 'fact'"
    " AND co.verdict IN ('wrong', 'restricted') AND NOT EXISTS (SELECT 1 FROM corrections cr"
    " WHERE cr.subject_kind = 'fact' AND cr.subject_id = co.subject_id AND cr.verdict = 'revealed')"
)


def edges_at_nodes(
    edge_type: str,
    src_ids: list[str] | None,
    dst_ids: list[str] | None,
    anchor_ids: list[str] | None,
) -> Sql | None:
    clauses = []
    params: dict[str, Any] = {"edge_type": edge_type}
    if src_ids:
        clauses.append("e.src = ANY(:src_ids)")
        params["src_ids"] = list(src_ids)
    if dst_ids:
        clauses.append("e.dst = ANY(:dst_ids)")
        params["dst_ids"] = list(dst_ids)
    if anchor_ids:
        clauses.append("(e.src = ANY(:anchor_ids) OR e.dst = ANY(:anchor_ids))")
        params["anchor_ids"] = list(anchor_ids)
    if not clauses:
        return None
    return Sql(f"SELECT e.id FROM edges e WHERE e.type = :edge_type AND {' AND '.join(clauses)}", params)


def with_endpoint_types(pin: Sql, src_type: str | None, dst_type: str | None) -> Sql:
    clauses = [pin.text]
    params = dict(pin.params)
    if src_type:
        clauses.append("e.src IN (SELECT tn.id FROM nodes tn WHERE tn.type = :pin_src_type)")
        params["pin_src_type"] = src_type
    if dst_type:
        clauses.append("e.dst IN (SELECT tn.id FROM nodes tn WHERE tn.type = :pin_dst_type)")
        params["pin_dst_type"] = dst_type
    return Sql(" AND ".join(clauses), params)


def edges_of_type(edge_type: str, src_id: str | None = None, dst_id: str | None = None) -> Sql:
    clauses = ["e.type = :edge_type"]
    params: dict[str, Any] = {"edge_type": edge_type}
    if src_id:
        clauses.append("e.src = :pin_src_id")
        params["pin_src_id"] = src_id
    if dst_id:
        clauses.append("e.dst = :pin_dst_id")
        params["pin_dst_id"] = dst_id
    return Sql(f"SELECT e.id FROM edges e WHERE {' AND '.join(clauses)}", params)


def second_hops_at(first: Sql, via_type: str, from_side: str, far_id: str | None) -> Sql:
    ends = f"SELECT e1.{from_side} AS id FROM edges e1 WHERE e1.id IN ({first})"
    far = " AND (e.src = :pin_far_id OR e.dst = :pin_far_id)" if far_id else ""
    params: dict[str, Any] = {**first.params, "via_edge_type": via_type}
    if far_id:
        params["pin_far_id"] = far_id
    return Sql(
        f"SELECT e.id FROM edges e JOIN ({ends}) h ON h.id = e.src WHERE e.type = :via_edge_type{far}"
        f" UNION SELECT e.id FROM edges e JOIN ({ends}) h ON h.id = e.dst WHERE e.type = :via_edge_type{far}",
        params,
    )


def second_hops_at_far(via_type: str, far_id: str) -> Sql:
    return Sql(
        "SELECT e.id, CASE WHEN e.src = :pin_far_id THEN e.dst ELSE e.src END AS near FROM edges e"
        " WHERE e.type = :via_edge_type AND (e.src = :pin_far_id OR e.dst = :pin_far_id)",
        {"via_edge_type": via_type, "pin_far_id": far_id},
    )


def nodes_of_type_among(ids: str, type_bind: str) -> Sql:
    return Sql(f"SELECT n.id FROM nodes n WHERE n.id IN ({ids}) AND n.type = :{type_bind}")


def gated_edges_select(src_type: str | None, dst_type: str | None, *, type_bind: str | None = None) -> Sql:
    joins: list[str] = []
    clauses: list[str] = [f"e.type = :{type_bind}"] if type_bind else []
    params: dict[str, Any] = {}
    if src_type:
        joins.append("JOIN nodes fs ON fs.id = e.src")
        clauses.append("fs.type = :src_type")
        params["src_type"] = src_type
    if dst_type:
        joins.append("JOIN nodes fd ON fd.id = e.dst")
        clauses.append("fd.type = :dst_type")
        params["dst_type"] = dst_type
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return Sql(
        f"SELECT e.id, e.src, e.dst FROM edge_visible v JOIN edges e ON e.id = v.subject_id {' '.join(joins)} {where}",
        params,
    )


def edge_page(
    scope: ReadScope,
    edge_type: str,
    node_pin: Sql | None,
    gate: Callable[[Sql | None], Sql],
    endpoint_visible: Callable[[str], Sql],
    src_type: str | None,
    dst_type: str | None,
    conn: Any,
) -> Sql:
    if node_pin is None and _endpoint_types_match_nothing(conn, edge_type, src_type, dst_type):
        return _NO_EDGES
    if node_pin is None and _type_first_plan(scope, conn, edge_type, src_type, dst_type):
        page = _type_first_edge_page(scope, edge_type, gate, endpoint_visible, src_type, dst_type)
        return Sql(page.text, {**page.params, "edge_type": edge_type})
    visible = gate(node_pin)
    src_ok, dst_ok = endpoint_visible("e.src"), endpoint_visible("e.dst")
    clauses = ["e.type = :edge_type"]
    params: dict[str, Any] = {"edge_type": edge_type}
    if src_type:
        clauses.append("fs.type = :src_type")
        params["src_type"] = src_type
    if dst_type:
        clauses.append("fd.type = :dst_type")
        params["dst_type"] = dst_type
    return Sql(
        f"WITH {visible} "
        "SELECT e.id, e.src, e.dst, e.type, fs.type AS src_type, fd.type AS dst_type, "
        "(e.id IN (SELECT subject_id FROM edge_revealed_ids)) AS revealed "
        "FROM edge_visible v JOIN edges e ON e.id = v.subject_id "
        "JOIN nodes fs ON fs.id = e.src JOIN nodes fd ON fd.id = e.dst "
        f"WHERE {' AND '.join(clauses)} AND {src_ok} AND {dst_ok} "
        "ORDER BY e.id LIMIT :limit_plus_one",
        {**merge_params(visible, src_ok, dst_ok), **params},
    )


def _endpoint_types_match_nothing(conn: Any, edge_type: str, src_type: str | None, dst_type: str | None) -> bool:
    if not (src_type or dst_type):
        return False
    typed = with_endpoint_types(edges_of_type(edge_type), src_type, dst_type)
    return not conn.execute(sa.text(f"SELECT EXISTS ({typed})"), typed.params).scalar()


_NO_EDGES = Sql(
    "SELECT e.id, e.src, e.dst, e.type, e.type AS src_type, e.type AS dst_type, FALSE AS revealed "
    "FROM edges e WHERE FALSE LIMIT :limit_plus_one",
    {},
)


def _type_first_plan(scope: ReadScope, conn: Any, edge_type: str, src_type: str | None, dst_type: str | None) -> bool:
    if scope.sp_active:
        return True
    if not (src_type or dst_type):
        return False
    return edge_type in _CORE_EDGE_TYPE_NAMES or _lacks_edge_collection(scope, conn)


def _lacks_edge_collection(scope: ReadScope, conn: Any) -> bool:
    readable = scope.accessible_collection_ids
    if readable is None:
        return False
    return bool(conn.execute(_LACKS_EDGE_COLLECTION, {"rs_readable": sorted(readable)}).scalar())


def _type_first_edge_page(
    scope: ReadScope,
    edge_type: str,
    gate: Callable[[Sql | None], Sql],
    endpoint_visible: Callable[[str], Sql],
    src_type: str | None,
    dst_type: str | None,
) -> Sql:
    visible = gate(scope.edges_of_type_candidates(edge_type, None, None))
    late = not scope.sp_active
    selected = gated_edges_select(None, None) if late else gated_edges_select(src_type, dst_type)
    src_ok, dst_ok = endpoint_visible("g.src"), endpoint_visible("g.dst")
    clauses = ["e.type = :edge_type"]
    params: dict[str, Any] = {}
    if late and src_type:
        clauses.append("fs.type = :src_type")
        params["src_type"] = src_type
    if late and dst_type:
        clauses.append("fd.type = :dst_type")
        params["dst_type"] = dst_type
    return Sql(
        f"WITH {visible}, gated AS MATERIALIZED ({selected}) "
        "SELECT e.id, e.src, e.dst, e.type, fs.type AS src_type, fd.type AS dst_type, "
        "(e.id IN (SELECT subject_id FROM edge_revealed_ids)) AS revealed "
        "FROM (SELECT * FROM gated ORDER BY id OFFSET 0) g "
        "JOIN edges e ON e.id = g.id JOIN nodes fs ON fs.id = e.src JOIN nodes fd ON fd.id = e.dst "
        f"WHERE {' AND '.join(clauses)} AND {src_ok} AND {dst_ok} "
        "ORDER BY g.id LIMIT :limit_plus_one",
        {**merge_params(visible, selected, src_ok, dst_ok), **params},
    )


class LazyFlag:
    def __init__(self, resolve: Callable[[], bool]) -> None:
        self._resolve = resolve
        self._value: bool | None = None

    def __bool__(self) -> bool:
        if self._value is None:
            self._value = bool(self._resolve())
        return self._value


@dataclass(frozen=True)
class SharePointReader:
    caller: HumanCaller


def _visibility_mode() -> str:
    from app.switches import switch_value

    mode = switch_value("graph_visibility_mode")
    return mode if mode == "all_evidence" else "any_evidence"


def merges_cross_collections() -> bool:
    return _visibility_mode() == "any_evidence"


def _and(*clauses: str) -> str:
    kept = [c for c in clauses if c != "TRUE"]
    if not kept:
        return "TRUE"
    return " AND ".join(kept)


@dataclass(frozen=True)
class ManagedReads:
    readers: tuple[str, ...] = ()
    authority_params: Mapping[str, Any] = field(default_factory=dict)
    original_access: str = "FALSE"


_PINNED_MANAGED_READS: ContextVar[tuple[Any, Any, ManagedReads] | None] = ContextVar(
    "pinned_managed_reads", default=None
)


@dataclass(frozen=True)
class AnyEvidenceSql:
    test: str
    cte: str = ""
    join: str = ""
    endpoint_filter: str = ""


@dataclass(frozen=True)
class EvidenceSplit:
    checked: str
    cte: str = ""
    open_arm: str = ""
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, eq=False)
class ReadScope:
    principal: Any
    reader: SharePointReader | None
    sp_enforced: bool
    bypass: bool | LazyFlag
    conn: Any = None
    narrow_to: frozenset[str] | None = None
    known_readable: Any = _UNKNOWN
    extra_corpora: frozenset[str] = frozenset()
    anchors: SourceAnchorGate | None = None
    managed_documents: bool = False
    _exclude_managed_files: bool = False
    managing: bool = False
    direct_search_files: tuple[tuple[str, str], ...] = ()

    @property
    def sp_active(self) -> bool:
        if not self.sp_enforced:
            return False
        if self.bypass:
            self._note_bypass_reach()
            return False
        return True

    def _note_bypass_reach(self) -> None:
        from src.audit_context import admin_bypass_noting, note_admin_bypass

        if self.narrow_to is not None:
            note_admin_bypass(collections=self.narrow_to)
            return
        if not admin_bypass_noting():
            return
        from src.request_memo import memoized

        names = memoized(
            ("sharepoint_collections_reached",),
            lambda: frozenset(
                row[0]
                for row in self._execute(
                    sa.text("SELECT DISTINCT corpus_id FROM corpus_files WHERE sp_origin = 'sharepoint'"), {}
                )
            ),
            **({} if self.conn is None else {"on": self.conn}),
        )
        note_admin_bypass(collections=names)

    @property
    def _anchor_reads(self) -> AnchorReads:
        return NO_ANCHORS if self.anchors is None else self.anchors.reads

    @property
    def source_anchors_exist(self) -> bool:
        return self._anchor_reads.exist

    @property
    def admin_surface_open(self) -> bool:
        return self.unrestricted

    def readable_evidence_files(self, conn: Any, fact_ids: list[str]) -> set[tuple[str, str]]:
        if not fact_ids:
            return set()
        rule = self.claim_visible("c")
        query = sa.text(
            f"SELECT DISTINCT c.fact_id, c.corpus_file_id FROM claims c WHERE c.fact_id = ANY(:rs_fact_ids) AND {rule.text}"
        )
        return {(row[0], row[1]) for row in conn.execute(query, {**rule.params, "rs_fact_ids": list(fact_ids)}).all()}

    def prepare_source_anchors(self) -> None:
        if self._anchor_reads.exist:
            _ = self._audience_context
            _ = self._readable_managed_collections

    def anchor_evidence_readable(self, corpus_id: str, corpus_file_id: str) -> bool:
        reads = self._anchor_reads
        return corpus_file_id in reads.file_ids or corpus_id in reads.all_collections

    @cached_property
    def _unwidened_collection_ids(self) -> frozenset[str] | None:
        if self.known_readable is _UNKNOWN:
            from app.auth.access import accessible_collection_ids

            if self.managing:
                ids = accessible_collection_ids(self.principal, self.conn, withhold_private=False)
            else:
                ids = accessible_collection_ids(self.principal, self.conn)
        else:
            ids = self.known_readable
        if ids is None:
            return None if self.narrow_to is None else without_anchor_collections(self.narrow_to)
        base = without_anchor_collections(ids)
        if self.narrow_to is not None:
            base = base & self.narrow_to
        return base

    @cached_property
    def accessible_collection_ids(self) -> frozenset[str] | None:
        base = self._unwidened_collection_ids
        if self.sp_active:
            base = self._with_readable_documents(base)
        if base is None:
            return None
        return without_anchor_collections(base | self.extra_corpora)

    @cached_property
    def readable_sets(self) -> ReadableSets:
        if not self.sp_active or self.reader is None:
            return NO_SETS
        from src.sharepoint_access.readability_cache import readable_sets_for

        return readable_sets_for(self.reader.caller.user_id)

    def _execute(self, query: Any, params: dict[str, Any]) -> list[Any]:
        if self.conn is not None:
            return list(self.conn.execute(query, params).all())
        from src.db_pg import get_engine

        with get_engine().connect() as own:
            return list(own.execute(query, params).all())

    def _with_readable_documents(self, candidates: frozenset[str] | None) -> frozenset[str]:
        if candidates is not None and not candidates:
            return frozenset()
        source = (
            "SELECT id FROM file_corpora" if candidates is None else "SELECT unnest(CAST(:rs_candidates AS text[]))"
        )
        params: dict[str, Any] = {"rs_candidates": sorted(candidates or ())}
        readable = [
            "(SELECT TRUE FROM corpus_files f WHERE f.corpus_id = c.id ORDER BY f.corpus_id, f.path LIMIT 1) IS NULL",
            (
                "(SELECT TRUE FROM corpus_files f WHERE f.corpus_id = c.id AND f.sp_origin <> 'sharepoint'"
                " ORDER BY f.corpus_id LIMIT 1)"
            ),
        ]
        if self.readable_sets.set_ids:
            text, sets_params = collection_has_bound_file_sql("c.id", self.readable_sets)
            readable.append(text)
            params.update(sets_params)
        query = sa.text(f"SELECT c.id FROM ({source}) AS c(id) WHERE {' OR '.join(readable)}")
        return frozenset(row[0] for row in self._execute(query, params))

    @cached_property
    def text_withheld_collections(self) -> frozenset[str]:
        if not self.sp_active:
            return frozenset()
        from src.audience_classes import text_withheld_collection_ids, tiered_collection_ids

        readable = self.accessible_collection_ids
        return text_withheld_collection_ids(self.principal, tiered_collection_ids() if readable is None else readable)

    @cached_property
    def _audience_context(self) -> tuple[list[str], list[str]]:
        readable = self.accessible_collection_ids
        if readable is None:
            return [], []

        from app.switches import switch_value
        from src.audience_classes import audience_class_map, audience_classes_readable_by_caller, tiered_collection_ids

        tiered_hidden = list(tiered_collection_ids()) if switch_value("acl_guarantee_mode") == "must_not" else []
        per_collection = audience_classes_readable_by_caller(self.principal, readable)
        class_map = audience_class_map()
        pairs = [f"{corpus_id}:{cls}" for corpus_id, classes in per_collection.items() for cls in classes]
        for corpus_id, classes in per_collection.items():
            ordered = [name for name, _group_ids in class_map.get(corpus_id, [])]
            for rank, name in enumerate(ordered):
                if name not in classes:
                    continue
                pairs.extend(f"{corpus_id}:{name}>{better}" for better in ordered[:rank] if better in classes)
            pairs.extend(f"{corpus_id}:>{name}" for name in ordered if name in classes)
        return tiered_hidden, pairs

    @property
    def tiered_hidden(self) -> list[str]:
        return self._audience_context[0]

    @property
    def audience_pairs(self) -> list[str]:
        return self._audience_context[1]

    @property
    def all_evidence(self) -> bool:
        return _visibility_mode() == "all_evidence"

    @property
    def reads_all_collections(self) -> bool:
        return not self.sp_active and self.accessible_collection_ids is None

    @property
    def document_evidence_open(self) -> bool:
        return self.reads_all_collections and (self._anchor_reads.every_kind_all or not self.all_evidence)

    @property
    def unrestricted(self) -> bool:
        return self.reads_all_collections and self._anchor_reads.every_kind_all

    @property
    def partly_open(self) -> bool:
        return self.document_evidence_open and not self.unrestricted

    def rollups_answer_for(self, corpus_id: str) -> bool:
        if self.unrestricted:
            return True
        if not self.document_evidence_open:
            return False
        return not is_anchor_collection(corpus_id) or corpus_id in self._anchor_reads.all_collections

    def _open_evidence(self, column: str) -> Sql:
        open_kinds = self._anchor_reads.all_collections
        if not open_kinds:
            return Sql(not_anchor_sql(column))
        return Sql(
            f"({not_anchor_sql(column)} OR {column} = ANY(:rs_anchor_all))",
            {"rs_anchor_all": sorted(open_kinds)},
        )

    def _evidence_split(
        self,
        *,
        prefix: str,
        membership: str,
        id_col: str,
        subject_kind: str,
        membership_where: str,
        claim_where: str,
        one_collection: bool,
        arm_columns: str,
    ) -> EvidenceSplit:
        opened = self._open_evidence("corpus_id")
        opened_claim = self._open_evidence("c.corpus_id")

        def ids(rule: str, claim_rule: str) -> str:
            return (
                f"SELECT {id_col} AS subject_id FROM {membership} WHERE {membership_where} AND {rule}"
                " AND EXISTS (SELECT 1 FROM graph_collection_stats)"
                f" UNION SELECT DISTINCT c.{id_col} AS subject_id FROM claims c WHERE {claim_where} AND {claim_rule}"
                " AND NOT EXISTS (SELECT 1 FROM graph_collection_stats)"
            )

        kept = (
            "NOT EXISTS (SELECT 1 FROM corrections co"
            f" WHERE co.subject_kind = '{subject_kind}' AND co.subject_id = i.subject_id"
            " AND co.verdict IN ('wrong', 'restricted'))"
        )
        has_open_evidence = (
            f"EXISTS (SELECT 1 FROM {membership} o WHERE o.{id_col} = i.subject_id"
            f" AND {self._open_evidence('o.corpus_id').text})"
            f" OR EXISTS (SELECT 1 FROM claims oc WHERE oc.{id_col} = i.subject_id"
            f" AND {self._open_evidence('oc.corpus_id').text} AND NOT EXISTS (SELECT 1 FROM graph_collection_stats))"
        )
        not_open = "" if one_collection else f" AND NOT ({has_open_evidence})"
        cte = (
            f", {prefix}open_candidates AS (SELECT i.subject_id FROM ({ids(opened.text, opened_claim.text)}) i"
            f" WHERE {kept})"
            f", {prefix}checked_candidates AS (SELECT i.subject_id FROM"
            f" ({ids(f'NOT {opened.text}', f'NOT {opened_claim.text}')}) i WHERE {kept}{not_open})"
        )
        return EvidenceSplit(
            checked=f"{prefix}checked_candidates",
            cte=cte,
            open_arm=f"SELECT {arm_columns} FROM {prefix}open_candidates o UNION ALL",
            params=opened.params,
        )

    def node_evidence_split(
        self, membership_where: str, claim_where: str, file_scoped: bool, one_collection: bool
    ) -> EvidenceSplit:
        if file_scoped or not self.partly_open:
            return EvidenceSplit(checked="candidates")
        return self._evidence_split(
            prefix="",
            membership="node_collection_membership",
            id_col="fact_id",
            subject_kind="fact",
            membership_where=membership_where,
            claim_where=claim_where,
            one_collection=one_collection,
            arm_columns="o.subject_id, (o.subject_id IN (SELECT subject_id FROM revealed_ids)) AS is_revealed",
        )

    def edge_evidence_split(
        self, membership_where: str, claim_where: str, *, paged: bool, one_collection: bool
    ) -> EvidenceSplit:
        if paged or not self.partly_open:
            return EvidenceSplit(checked="edge_candidates")
        return self._evidence_split(
            prefix="edge_",
            membership="edge_collection_membership",
            id_col="edge_id",
            subject_kind="edge",
            membership_where=membership_where,
            claim_where=claim_where,
            one_collection=one_collection,
            arm_columns="o.subject_id",
        )

    def admin_fast_path(self, caller_is_admin: bool) -> bool:
        return caller_is_admin and self.unrestricted

    @property
    def membership_shortcuts_valid(self) -> bool:
        return not self.sp_active

    @property
    def results_cacheable(self) -> bool:
        if not self.managed_documents:
            return True
        from src.ingest.document_source_access import reserved_collection_ids

        return not reserved_collection_ids()

    @property
    def cache_key(self) -> tuple[Any, ...]:
        readable = self.accessible_collection_ids
        key = (
            None if readable is None else tuple(sorted(readable)),
            tuple(sorted(self.audience_pairs)),
            tuple(sorted(self.tiered_hidden)),
            self.sp_enforced,
            bool(self.bypass),
            self.readable_sets.digest if self.sp_active else None,
            self._exclude_managed_files,
        )
        reads = self._anchor_reads
        return (*key, reads.digest) if reads.exist else key

    def narrowed(self, corpus_ids) -> ReadScope:
        wanted = frozenset(corpus_ids)
        narrow = wanted if self.narrow_to is None else self.narrow_to & wanted
        direct_files = tuple(pair for pair in self.direct_search_files if pair[1] in wanted)
        return dataclasses.replace(
            self, narrow_to=narrow, extra_corpora=self.extra_corpora & narrow, direct_search_files=direct_files
        )

    def without_managed_files(self) -> ReadScope:
        return dataclasses.replace(self, _exclude_managed_files=True) if self.managed_documents else self

    def widened_by_file_grant(self, corpus_id: str) -> ReadScope:
        if is_anchor_collection(corpus_id):
            return self
        return dataclasses.replace(self, extra_corpora=self.extra_corpora | {corpus_id})

    def can_read_corpus(self, corpus_id: str) -> bool:
        if is_anchor_collection(corpus_id):
            return False
        if self.sp_enforced and self.bypass:
            from src.audit_context import note_admin_bypass

            note_admin_bypass(collections=[corpus_id])
        readable = self.accessible_collection_ids
        return readable is None or corpus_id in readable

    async def can_open_folder(self, nearest_acl_set: Callable[[], Awaitable[int | None]]) -> bool:
        if not self.sp_active:
            return True
        set_id = await nearest_acl_set()
        return set_id is not None and set_id in self.readable_sets.set_ids

    def folder_path(self, rel_path: str) -> dict[str, str]:
        return {} if self.sp_active else {"path": rel_path}

    def folder_result_projection(self, payload: dict[str, Any], result: dict[str, Any] | None) -> dict[str, Any]:
        if not self.sp_active:
            counts = None if result is None else {key: int(result.get(key) or 0) for key in FOLDER_COUNT_KEYS}
            return {**self.folder_path(str(payload.get("rel_path") or "")), "counts": counts}
        if result is None:
            return {"counts": None}
        return {"counts": self._readable_folder_counts(result), "permission_check": "waiting"}

    def _readable_folder_counts(self, result: dict[str, Any]) -> dict[str, int]:
        outcomes = result.get("file_outcomes")
        if not isinstance(outcomes, dict):
            return dict.fromkeys(FOLDER_COUNT_KEYS, 0)
        ids = {key: [str(x) for x in outcomes.get(key) or []] for key in FOLDER_COUNT_KEYS}
        files = self.readable_files("f")
        filters = ", ".join(
            f"count(*) FILTER (WHERE f.id = ANY(CAST(:rs_{key} AS text[])))" for key in FOLDER_COUNT_KEYS
        )
        row = self._execute(
            sa.text(f"SELECT {filters} FROM {files.text} WHERE f.id = ANY(CAST(:rs_job_files AS text[]))"),
            {
                **files.params,
                **{f"rs_{key}": value for key, value in ids.items()},
                "rs_job_files": sorted({x for value in ids.values() for x in value}),
            },
        )[0]
        return {key: int(value) for key, value in zip(FOLDER_COUNT_KEYS, row, strict=True)}

    def _anchors_excluded(self, column: str) -> Sql:
        return Sql(not_anchor_sql(column)) if self._anchor_reads.exist else _TRUE

    def _collection_clause(self, column: str) -> Sql:
        readable = self.accessible_collection_ids
        if readable is None:
            return self._anchors_excluded(column)
        return Sql(f"{column} = ANY(:rs_readable)", {"rs_readable": sorted(readable)})

    def _anchor_arm(self, file_col: str, corpus_col: str) -> Sql | None:
        reads = self._anchor_reads
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if reads.file_ids:
            clauses.append(f"{file_col} = ANY(:rs_anchor_files)")
            params["rs_anchor_files"] = sorted(reads.file_ids)
        if reads.all_collections:
            clauses.append(f"{corpus_col} = ANY(:rs_anchor_all)")
            params["rs_anchor_all"] = sorted(reads.all_collections)
        return Sql(" OR ".join(clauses), params) if clauses else None

    def _claim_rule(self, alias: str) -> Sql:
        readable = self.accessible_collection_ids
        parts: list[Sql] = []
        column = f"{alias}.corpus_id"
        arm = self._anchor_arm(f"{alias}.corpus_file_id", column)
        if readable is not None:
            audience = f"{alias}.audience"
            document_rule = Sql(
                f"({column} = ANY(:rs_readable) AND ("
                f"({audience} IS NULL AND NOT ({column} = ANY(:rs_tiered_hidden)))"
                f" OR (({column} || ':' || {audience}) = ANY(:rs_audience_pairs))"
                "))",
                {
                    "rs_readable": sorted(readable),
                    "rs_tiered_hidden": self.tiered_hidden,
                    "rs_audience_pairs": self.audience_pairs,
                },
            )
            parts.append(
                document_rule
                if arm is None
                else Sql(f"({document_rule.text} OR {arm.text})", merge_params(document_rule, arm))
            )
        elif not self._anchor_reads.every_kind_all:
            parts.append(
                Sql(not_anchor_sql(column))
                if arm is None
                else Sql(f"({not_anchor_sql(column)} OR {arm.text})", arm.params)
            )
        parts.append(self.revealed_claim_visible(alias))
        text = _and(*(p.text for p in parts))
        return Sql(text, merge_params(*parts))

    def tune_search_connection(self, conn: Any) -> None:
        if self.sp_enforced:
            raise_search_work_mem(conn)

    def _readable_collection_filter(self, column: str) -> Sql:
        readable = self._unwidened_collection_ids
        if readable is None:
            return self._anchors_excluded(column)
        return Sql(f"{column} = ANY(:rs_readable)", {"rs_readable": sorted(readable | self.extra_corpora)})

    @cached_property
    def _non_sharepoint_ids(self) -> tuple[str, ...] | None:
        collection = self._readable_collection_filter("f.corpus_id")
        unbound = Sql("TRUE")
        if self.readable_sets.set_ids:
            text, params = bound_file_exists_sql("f.id", self.readable_sets)
            unbound = Sql(f"NOT {text}", params)
        where = _and("f.sp_origin <> 'sharepoint'", collection.text, unbound.text)
        query = sa.text(f"SELECT f.id FROM corpus_files f WHERE {where} LIMIT :rs_limit")
        params = {**merge_params(collection, unbound), "rs_limit": MAX_FILE_ID_ARRAY + 1}
        ids = tuple(row[0] for row in self._execute(query, params))
        return None if len(ids) > MAX_FILE_ID_ARRAY else ids

    @cached_property
    def readable_file_ids(self) -> tuple[str, ...] | None:
        if not self.sp_active:
            return None
        non_sharepoint = self._non_sharepoint_ids
        if non_sharepoint is None:
            return None
        if not self.readable_sets.set_ids:
            return non_sharepoint
        room = MAX_FILE_ID_ARRAY - len(non_sharepoint)
        text, params = bound_file_ids_sql(self.readable_sets)
        query = sa.text(f"{text} LIMIT :rs_limit")
        bound = tuple(row[0] for row in self._execute(query, {**params, "rs_limit": room + 1}))
        return None if len(bound) > room else non_sharepoint + bound

    def _sharepoint_rows(self, table: str, id_col: str, alias: str, clauses: list[Sql]) -> Sql:
        ids = self.readable_file_ids
        if ids is not None:
            where = _and(*(c.text for c in clauses), f"rs_i.{id_col} = ANY(:rs_file_ids)")
            return Sql(
                f"(SELECT * FROM {table} rs_i WHERE {where}) AS {alias}",
                {**merge_params(*clauses), "rs_file_ids": list(ids)},
            )
        branches: list[Sql] = []
        if self.readable_sets.set_ids:
            text, params = bound_file_ids_sql(self.readable_sets)
            branches.append(Sql(f"rs_i.{id_col} IN ({text})", params))
        non_sharepoint = self._non_sharepoint_ids
        if non_sharepoint is None:
            unbound = Sql("TRUE")
            if self.readable_sets.set_ids:
                text, params = bound_file_exists_sql("rs_n.id", self.readable_sets)
                unbound = Sql(f"NOT {text}", params)
            branches.append(
                Sql(
                    f"rs_i.{id_col} IN (SELECT rs_n.id FROM corpus_files rs_n "
                    f"WHERE rs_n.sp_origin <> 'sharepoint' AND {unbound.text})",
                    unbound.params,
                )
            )
        elif non_sharepoint:
            branches.append(
                Sql(f"rs_i.{id_col} = ANY(:rs_non_sharepoint_ids)", {"rs_non_sharepoint_ids": list(non_sharepoint)})
            )
        if not branches:
            return Sql(f"(SELECT * FROM {table} rs_i WHERE FALSE) AS {alias}")
        selects = [
            f"SELECT * FROM {table} rs_i WHERE {_and(*(c.text for c in clauses), branch.text)}" for branch in branches
        ]
        return Sql(f"({' UNION ALL '.join(selects)}) AS {alias}", merge_params(*clauses, *branches))

    def _managed_reader_ids(self) -> tuple[str, ...]:
        from src.sharepoint_access.turn_marks import chat_bound
        from src.source_access.principal import is_view_as, resolve_passthrough_human
        from src.source_access.refusals import SourceAccessRefusal

        if chat_bound() or isinstance(self.principal, AgentPrincipal) or is_view_as(self.principal):
            return ()
        if isinstance(self.principal, DataAppViewerPrincipal) and self.principal.chat_session_id:
            return ()
        try:
            caller = resolve_passthrough_human(self.principal)
        except SourceAccessRefusal:
            return ()
        readers = {caller.user_id}
        if isinstance(self.principal, DataAppViewerPrincipal):
            readers.add(self.principal.owner_user_id)
        return tuple(sorted(readers))

    def _managed_reads(self) -> ManagedReads:
        pinned = _PINNED_MANAGED_READS.get()
        if pinned is not None and pinned[0] is self.principal and pinned[1] is self.conn:
            return pinned[2]
        return self._resolve_managed_reads()

    def _resolve_managed_reads(self) -> ManagedReads:
        from src.ingest.document_source_access import reserved_collection_ids

        readers = self._managed_reader_ids() if reserved_collection_ids() else ()
        if not readers:
            return ManagedReads()
        from app.auth.access import accessible_collection_ids
        from src.request_memo import without_request_memo
        from src.sharepoint_access.managed_authority import managed_reader_authority_params

        params: dict[str, Any] = managed_reader_authority_params()
        original_access = "FALSE"
        if params["managed_sp_policy"] is not None:
            with without_request_memo():
                readable = accessible_collection_ids(self.principal, self.conn, admin_sees_all=False)
            if readable is not None:
                params["rs_sp_original"] = sorted(without_anchor_collections(readable))
                original_access = "sp_original.id = ANY(:rs_sp_original)"
        return ManagedReads(readers, params, original_access)

    @contextmanager
    def pinned_managed_reads(self) -> Iterator[None]:
        if not self.managed_documents or self._exclude_managed_files:
            yield
            return
        token = _PINNED_MANAGED_READS.set((self.principal, self.conn, self._managed_reads()))
        try:
            yield
        finally:
            _PINNED_MANAGED_READS.reset(token)

    @staticmethod
    def _managed_authority_rule(managed: ManagedReads, reader: str, connection: str) -> Sql:
        from src.sharepoint_access.managed_authority import managed_reader_authority_sql

        return Sql(
            managed_reader_authority_sql(reader, connection, managed.original_access), dict(managed.authority_params)
        )

    def managed_snapshot_complete(self, collection_id: str) -> bool:
        if not self.managed_documents:
            return False
        managed = self._managed_reads()
        readers = managed.readers
        if not readers or not self.can_read_corpus(collection_id):
            return False
        authority = self._managed_authority_rule(managed, "dra", "dsc")
        query = sa.text(
            f"""
            SELECT count(DISTINCT dra.user_id)
            FROM document_reader_access dra
            JOIN users dru ON dru.id = dra.user_id AND dru.active AND dru.deactivated_at IS NULL
            JOIN source_connections dsc ON dsc.id = dra.connection_id AND dsc.config = dra.connection_config
            JOIN file_corpora dfc ON dfc.id = dra.collection_id AND dfc.deleted_at IS NULL
            WHERE dra.collection_id = :rs_managed_collection
              AND dra.user_id = ANY(:rs_managed_readers)
              AND dra.verified_until > statement_timestamp()
              AND dra.evidence_verified_until = dra.verified_until
              AND {authority.text}
              AND (dra.credential_name IS NULL OR EXISTS (
                  SELECT 1 FROM system_secrets ds WHERE ds.name = dra.credential_name
                    AND ds.updated_at = dra.credential_updated_at
              ))
              AND dra.verified_count = (
                  SELECT count(*) FROM document_reader_files drf
                  JOIN corpus_files df ON df.id = drf.file_id AND df.sha256 = drf.file_sha256
                  WHERE drf.connection_id = dra.connection_id AND drf.user_id = dra.user_id
                    AND df.corpus_id = dra.collection_id AND df.processing_status = 'indexed'
              )
            """
        )
        rows = self._execute(
            query, {**authority.params, "rs_managed_collection": collection_id, "rs_managed_readers": list(readers)}
        )
        return rows[0][0] == len(readers)

    def _managed_file_rule(self, corpus_col: str, file_col: str) -> Sql:
        if not self.managed_documents:
            return _TRUE
        ordinary = f"NOT EXISTS (SELECT 1 FROM document_source_collections dsc WHERE dsc.collection_id = {corpus_col})"
        if self._exclude_managed_files:
            return Sql(ordinary)
        managed = self._managed_reads()
        readers = managed.readers
        if not readers:
            return Sql(ordinary)
        authority = self._managed_authority_rule(managed, "dra", "dconn")
        return Sql(
            f"({ordinary} OR ("
            " SELECT count(DISTINCT dra.user_id)"
            " FROM document_source_collections dsc"
            " JOIN document_reader_access dra USING (collection_id, connection_id)"
            " JOIN file_corpora dfc ON dfc.id = dra.collection_id AND dfc.deleted_at IS NULL"
            " JOIN document_reader_files drf USING (connection_id, user_id)"
            " JOIN users dru ON dru.id = dra.user_id AND dru.active AND dru.deactivated_at IS NULL"
            " JOIN source_connections dconn ON dconn.id = dra.connection_id AND dconn.config = dra.connection_config"
            " JOIN corpus_files df ON df.id = drf.file_id AND df.sha256 = drf.file_sha256"
            f" WHERE dsc.collection_id = {corpus_col} AND drf.file_id = {file_col}"
            " AND df.corpus_id = dsc.collection_id AND df.processing_status = 'indexed'"
            " AND dra.verified_until > statement_timestamp()"
            " AND (dra.credential_name IS NULL OR EXISTS ("
            " SELECT 1 FROM system_secrets ds WHERE ds.name = dra.credential_name"
            " AND ds.updated_at = dra.credential_updated_at))"
            " AND dra.user_id = ANY(:rs_managed_readers)"
            f" AND {authority.text}"
            ") = :rs_managed_reader_count)",
            {**authority.params, "rs_managed_readers": list(readers), "rs_managed_reader_count": len(readers)},
        )

    def readable_files(self, alias: str) -> Sql:
        collection = self._collection_clause("rs_i.corpus_id")
        managed = self._managed_file_rule("rs_i.corpus_id", "rs_i.id")
        where = _and(collection.text, managed.text)
        if self.sp_active:
            rows = self._sharepoint_rows("corpus_files", "id", alias, [collection, managed])
        elif where == "TRUE":
            rows = Sql(f"(SELECT * FROM corpus_files) AS {alias}")
        else:
            rows = Sql(f"(SELECT * FROM corpus_files rs_i WHERE {where}) AS {alias}", merge_params(collection, managed))
        return self._include_direct_search_files(rows, "corpus_files", "id", alias, managed)

    def readable_chunks(self, alias: str) -> Sql:
        if self.sp_active:
            collection = self._collection_clause("rs_i.corpus_id")
            withheld = self._text_withheld_clause("rs_i.corpus_id")
            managed = self._managed_file_rule("rs_i.corpus_id", "rs_i.file_id")
            rows = self._sharepoint_rows("corpus_chunks", "file_id", alias, [collection, withheld, managed])
            return self._include_direct_search_files(rows, "corpus_chunks", "file_id", alias, managed)
        return self.chunks_in_readable_collections(alias)

    def current_chunk_passages(self, chunk_ids: list[str]) -> dict[str, tuple[str, str, str | None]]:
        if not chunk_ids:
            return {}
        chunks = self.readable_chunks("rc")
        files = self.readable_files("rf")
        query = sa.text(
            f"SELECT rc.id, rc.text, rf.filename, rc.section_path FROM {chunks.text} "
            f"JOIN {files.text} ON rf.id = rc.file_id AND rf.corpus_id = rc.corpus_id "
            "WHERE rc.id = ANY(:rs_reviewed_chunks)"
        )
        params = {**merge_params(chunks, files), "rs_reviewed_chunks": chunk_ids}
        return {row[0]: (row[1], row[2], row[3]) for row in self._execute(query, params)}

    def chunks_in_readable_collections(self, alias: str) -> Sql:
        collection = self._collection_clause("rs_i.corpus_id")
        withheld = self._text_withheld_clause("rs_i.corpus_id")
        managed = self._managed_file_rule("rs_i.corpus_id", "rs_i.file_id")
        where = _and(collection.text, withheld.text, managed.text)
        if where == "TRUE":
            rows = Sql(f"(SELECT * FROM corpus_chunks) AS {alias}")
        else:
            rows = Sql(
                f"(SELECT * FROM corpus_chunks rs_i WHERE {where}) AS {alias}",
                merge_params(collection, withheld, managed),
            )
        return self._include_direct_search_files(rows, "corpus_chunks", "file_id", alias, managed)

    def _include_direct_search_files(self, rows: Sql, table: str, file_column: str, alias: str, managed: Sql) -> Sql:
        if not self.direct_search_files:
            return rows
        files, corpora = zip(*self.direct_search_files, strict=True)
        return Sql(
            f"(SELECT * FROM {rows.text} UNION ALL SELECT rs_i.* FROM {table} rs_i "
            f"JOIN unnest(CAST(:rs_direct_files AS text[]), CAST(:rs_direct_corpora AS text[])) AS rs_g(file_id, corpus_id) "
            f"ON rs_i.{file_column} = rs_g.file_id AND rs_i.corpus_id = rs_g.corpus_id WHERE {managed.text}) AS {alias}",
            {**merge_params(rows, managed), "rs_direct_files": list(files), "rs_direct_corpora": list(corpora)},
        )

    def _text_withheld_clause(self, column: str) -> Sql:
        withheld = self.text_withheld_collections
        if not withheld:
            return _TRUE
        return Sql(f"NOT ({column} = ANY(:rs_text_withheld))", {"rs_text_withheld": sorted(withheld)})

    def _bound_file(self, file_id_col: str) -> Sql:
        if not self.readable_sets.set_ids:
            return Sql("FALSE")
        text, params = bound_file_exists_sql(file_id_col, self.readable_sets)
        return Sql(text, params)

    def _row_file_rule(self, file_id_col: str) -> Sql:
        if not self.sp_active:
            return _TRUE
        bound = self._bound_file(file_id_col)
        non_sharepoint = (
            f"EXISTS (SELECT 1 FROM corpus_files rs_f WHERE rs_f.id = {file_id_col} AND rs_f.sp_origin <> 'sharepoint')"
        )
        if bound.text == "FALSE":
            return Sql(non_sharepoint)
        return Sql(f"({non_sharepoint} OR {bound.text})", bound.params)

    def readable_file_sources(self, alias: str) -> Sql:
        files = self.readable_files("rs_f")
        return Sql(
            f"(SELECT rs_s.* FROM corpus_file_sources rs_s JOIN {files.text} ON rs_f.id = rs_s.corpus_file_id) AS {alias}",
            dict(files.params),
        )

    def readable_claims(self, alias: str) -> Sql:
        rule = self._claim_rule("rs_i")
        if rule.text == "TRUE":
            return Sql(f"(SELECT * FROM claims) AS {alias}")
        return Sql(f"(SELECT * FROM claims rs_i WHERE {rule.text}) AS {alias}", dict(rule.params))

    def claim_visible(self, alias: str) -> Sql:
        return self._claim_rule(alias)

    def revealed_claim_visible(self, alias: str) -> Sql:
        rule = self._row_file_rule(f"{alias}.corpus_file_id")
        managed = self._managed_file_rule(f"{alias}.corpus_id", f"{alias}.corpus_file_id")
        anchor_rule = not_anchor_sql(f"{alias}.corpus_id") if self._anchor_reads.disabled else "TRUE"
        return Sql(_and(anchor_rule, rule.text, managed.text), merge_params(rule, managed))

    def best_variant(self, alias: str) -> Sql:
        if not any(">" in pair for pair in self.audience_pairs):
            return _TRUE
        readable = self.readable_claims("o")
        return Sql(
            f"NOT EXISTS (SELECT 1 FROM {readable.text}"
            f" WHERE o.corpus_file_id = {alias}.corpus_file_id"
            f" AND COALESCE(o.fact_id, o.edge_id) = COALESCE({alias}.fact_id, {alias}.edge_id)"
            " AND o.audience IS NOT NULL"
            f" AND ({alias}.corpus_id || ':' || COALESCE({alias}.audience, '') || '>' || o.audience)"
            " = ANY(:rs_audience_pairs))",
            {**readable.params, "rs_audience_pairs": self.audience_pairs},
        )

    @cached_property
    def _legacy_alias_collections(self) -> list[str]:
        readable = self.accessible_collection_ids or frozenset()
        if not readable:
            return []
        query = sa.text(
            "SELECT c.id FROM unnest(CAST(:rs_candidates AS text[])) AS c(id) "
            "WHERE NOT EXISTS (SELECT 1 FROM corpus_files f WHERE f.corpus_id = c.id AND f.sp_origin = 'sharepoint')"
        )
        rows = self._execute(query, {"rs_candidates": sorted(readable)})
        return sorted(row[0] for row in rows if row[0] not in self._readable_managed_collections)

    @cached_property
    def _readable_managed_collections(self) -> frozenset[str]:
        readable = self.accessible_collection_ids
        if not self.managed_documents or not readable:
            return frozenset()
        query = sa.text(
            "SELECT collection_id FROM document_source_collections WHERE collection_id = ANY(:rs_candidates)"
        )
        return frozenset(row[0] for row in self._execute(query, {"rs_candidates": sorted(readable)}))

    def _managed_alias_files(self, alias: str) -> Sql | None:
        managed = self._readable_managed_collections
        if not managed:
            return None
        rule = self.file_visible("sf")
        return Sql(
            "EXISTS (SELECT 1 FROM node_alias_file_sources s JOIN corpus_files sf ON sf.id = s.corpus_file_id "
            f"WHERE s.type = {alias}.type AND s.natural_key = {alias}.natural_key"
            f" AND sf.corpus_id = ANY(:rs_alias_managed) AND {rule.text})",
            {"rs_alias_managed": sorted(managed), **rule.params},
        )

    def _anchor_alias_arm(self, alias: str) -> Sql | None:
        reads = self._anchor_reads
        match = f"s.type = {alias}.type AND s.natural_key = {alias}.natural_key"
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if reads.file_ids:
            clauses.append(
                f"EXISTS (SELECT 1 FROM node_alias_file_sources s WHERE {match}"
                " AND s.corpus_file_id = ANY(:rs_anchor_files))"
            )
            params["rs_anchor_files"] = sorted(reads.file_ids)
        if reads.all_collections:
            clauses.append(
                f"EXISTS (SELECT 1 FROM node_alias_sources s WHERE {match} AND s.corpus_id = ANY(:rs_anchor_all))"
            )
            params["rs_anchor_all"] = sorted(reads.all_collections)
        return Sql(" OR ".join(clauses), params) if clauses else None

    @staticmethod
    def _alias_anchor_only(alias: str) -> str:
        match = f"s.type = {alias}.type AND s.natural_key = {alias}.natural_key"
        return (
            f"EXISTS (SELECT 1 FROM node_alias_sources s WHERE {match} AND NOT {not_anchor_sql('s.corpus_id')})"
            f" AND NOT EXISTS (SELECT 1 FROM node_alias_sources s WHERE {match} AND {not_anchor_sql('s.corpus_id')})"
        )

    def readable_natural_keys(self, conn: Any, corrections: list[dict[str, Any]]) -> list[Any]:
        edges = [c["subject_id"] for c in corrections if c["subject_kind"] == "edge"]
        ends: dict[str, tuple[str, str]] = {}
        if edges:
            rows = conn.execute(sa.text("SELECT id, src, dst FROM edges WHERE id = ANY(:rs_ids)"), {"rs_ids": edges})
            ends = {row[0]: (row[1], row[2]) for row in rows}
        wanted: set[tuple[str, str]] = set()
        for c in corrections:
            keys = c.get("natural_keys")
            if c["subject_kind"] == "fact" and isinstance(keys, dict):
                wanted.update((c["subject_id"], name) for name in keys.get("aliases") or [] if isinstance(name, str))
            elif isinstance(keys, list) and len(keys) == 3 and c["subject_id"] in ends:
                src, dst = ends[c["subject_id"]]
                wanted.update(pair for pair in ((src, keys[0]), (dst, keys[2])) if isinstance(pair[1], str))
        readable: set[tuple[str, str]] = set()
        if wanted:
            rule = self.alias_visible("na", "FALSE")
            query = sa.text(
                "SELECT na.fact_id, na.natural_key FROM node_aliases na"
                " WHERE na.fact_id = ANY(:rs_fact_ids) AND na.natural_key = ANY(:rs_names)"
                f" AND {rule.text}"
            )
            params = {
                **rule.params,
                "rs_fact_ids": sorted({fact for fact, _ in wanted}),
                "rs_names": sorted({name for _, name in wanted}),
            }
            readable = {(row[0], row[1]) for row in conn.execute(query, params)}
        out: list[Any] = []
        for c in corrections:
            keys = c.get("natural_keys")
            if c["subject_kind"] == "fact" and isinstance(keys, dict):
                names = [n for n in keys.get("aliases") or [] if (c["subject_id"], n) in readable]
                out.append({**keys, "aliases": names})
            elif isinstance(keys, list) and len(keys) == 3:
                src, dst = ends.get(c["subject_id"], ("", ""))
                out.append(
                    [
                        keys[0] if (src, keys[0]) in readable else None,
                        keys[1],
                        keys[2] if (dst, keys[2]) in readable else None,
                    ]
                )
            else:
                out.append(None)
        return out

    def single_alias_fallback_filter(self, alias: str) -> str:
        if not self._anchor_reads.exist:
            return ""
        return (
            f" AND NOT bool_or({self._alias_anchor_only(alias)})"
            f" AND NOT bool_or({alias}.natural_key ~ '{SOURCE_NODE_KEY_PATTERN}')"
        )

    def _alias_revealed(self, alias: str, revealed_expr: str) -> str:
        if not self._anchor_reads.exist:
            return revealed_expr
        return f"(({revealed_expr}) AND NOT ({self._alias_anchor_only(alias)}))"

    def _admin_alias_visible(self, alias: str, revealed_expr: str) -> Sql:
        arm = self._anchor_alias_arm(alias)
        admitted = f" OR {arm.text}" if arm else ""
        revealed = self._alias_revealed(alias, revealed_expr)
        return Sql(f"({revealed} OR NOT ({self._alias_anchor_only(alias)}){admitted})", arm.params if arm else {})

    def alias_visible(self, alias: str, revealed_expr: str) -> Sql:
        readable = self.accessible_collection_ids
        arm = self._anchor_alias_arm(alias)
        if not self.sp_active:
            if readable is None:
                if self._anchor_reads.every_kind_all:
                    return _TRUE
                return self._admin_alias_visible(alias, revealed_expr)
            extras = [part for part in (self._managed_alias_files(alias), arm) if part]
            return Sql(
                f"({self._alias_revealed(alias, revealed_expr)} OR EXISTS ("
                "SELECT 1 FROM node_alias_sources s "
                f"WHERE s.type = {alias}.type AND s.natural_key = {alias}.natural_key"
                f" AND s.corpus_id = ANY(:rs_alias_unmanaged)){''.join(f' OR {part.text}' for part in extras)})",
                {"rs_alias_unmanaged": sorted(readable - self._readable_managed_collections), **merge_params(*extras)},
            )
        collection = self._collection_clause("sf.corpus_id")
        file_rule = self.file_visible("sf")
        anchored = f" OR {arm.text}" if arm else ""
        return Sql(
            "(EXISTS (SELECT 1 FROM node_alias_file_sources s JOIN corpus_files sf ON sf.id = s.corpus_file_id "
            f"WHERE s.type = {alias}.type AND s.natural_key = {alias}.natural_key"
            f" AND {_and(collection.text, file_rule.text)}){anchored}"
            " OR EXISTS (SELECT 1 FROM node_alias_sources s "
            f"WHERE s.type = {alias}.type AND s.natural_key = {alias}.natural_key"
            " AND s.corpus_id = ANY(:rs_alias_collections)"
            f" AND (EXISTS (SELECT 1 FROM claims sc WHERE sc.fact_id = {alias}.fact_id AND sc.corpus_id = s.corpus_id)"
            " OR EXISTS (SELECT 1 FROM claims sc JOIN edges se ON se.id = sc.edge_id"
            f" WHERE (se.src = {alias}.fact_id OR se.dst = {alias}.fact_id) AND sc.corpus_id = s.corpus_id))))",
            {
                **merge_params(collection, file_rule),
                **(arm.params if arm else {}),
                "rs_alias_collections": self._legacy_alias_collections,
            },
        )

    def any_evidence_sql(self, vis_ec: Sql, *, unbounded: bool = False) -> AnyEvidenceSql:
        reads = self._anchor_reads
        if self.all_evidence or ((not reads.exist or reads.disabled) and not unbounded):
            return AnyEvidenceSql(
                test="EXISTS (SELECT 1 FROM counted_claims cc WHERE cc.subject_id = cand.subject_id)\n"
                f"                            OR EXISTS (SELECT 1 FROM endpoint_claims ec WHERE ec.subject_id = cand.subject_id AND {vis_ec})"
            )
        return AnyEvidenceSql(
            cte=f"any_evidence AS (SELECT subject_id FROM counted_claims UNION "
            f"SELECT ec.subject_id FROM endpoint_claims ec WHERE {vis_ec}),\n            ",
            join=" LEFT JOIN any_evidence ae ON ae.subject_id = cand.subject_id",
            test="ae.subject_id IS NOT NULL",
            endpoint_filter="AND FALSE" if unbounded else "",
        )

    def source_record_urls(self, conn: Any, rows: Iterable[Any]) -> dict[str, str]:
        anchored = [row["corpus_file_id"] for row in rows if is_anchor_collection(row["corpus_id"])]
        if not anchored:
            return {}
        query = sa.text("SELECT corpus_file_id, source_url FROM corpus_file_sources WHERE corpus_file_id = ANY(:ids)")
        return {row[0]: row[1] for row in conn.execute(query, {"ids": anchored}).all()}

    @cached_property
    def _audience_corpora(self) -> frozenset[str]:
        return frozenset(pair.split(":", 1)[0] for pair in self.audience_pairs)

    def acl_membership_visible(self, alias: str) -> Sql:
        readable = self.accessible_collection_ids or frozenset()
        corpora = sorted(readable - self._audience_corpora - set(self.tiered_hidden))
        if not corpora:
            return Sql("FALSE")
        return Sql(
            f"{alias}.corpus_id = ANY(:rs_membership_corpora)"
            f" AND ({alias}.acl_set_id = 0 OR {alias}.acl_set_id = ANY(:rs_sp_sets))",
            {"rs_membership_corpora": corpora, "rs_sp_sets": list(self.readable_sets.set_ids)},
        )

    def fact_claim_visible(self, alias: str, fact_expr: str) -> Sql:
        if not self.sp_active:
            rule = self.claim_visible(alias)
            return Sql(
                f"EXISTS (SELECT 1 FROM claims {alias} WHERE {alias}.fact_id = {fact_expr} AND {rule.text})",
                rule.params,
            )
        membership = self.acl_membership_visible(f"{alias}_m")
        audience = self.audience_claims_visible(alias)
        anchored = self.anchored_claims_visible(f"{alias}_a")
        anchored_or = (
            ""
            if anchored.text == "FALSE"
            else f" OR EXISTS (SELECT 1 FROM claims {alias}_a WHERE {alias}_a.fact_id = {fact_expr} AND {anchored.text})"
        )
        return Sql(
            f"(EXISTS (SELECT 1 FROM node_collection_acl_membership {alias}_m"
            f" WHERE {alias}_m.fact_id = {fact_expr} AND {membership.text})"
            f" OR EXISTS (SELECT 1 FROM claims {alias} WHERE {alias}.fact_id = {fact_expr} AND {audience.text}){anchored_or})",
            merge_params(membership, audience, anchored),
        )

    def anchored_claims_visible(self, alias: str) -> Sql:
        arm = self._anchor_arm(f"{alias}.corpus_file_id", f"{alias}.corpus_id")
        if arm is None:
            return Sql("FALSE")
        rule = self.revealed_claim_visible(alias)
        return Sql(_and(f"({arm.text})", rule.text), merge_params(arm, rule))

    def node_visible(self, expr: str) -> Sql:
        vis = self.claim_visible("rc")
        relevant = (
            f"(SELECT rc0.corpus_id, rc0.audience, rc0.corpus_file_id FROM claims rc0 WHERE rc0.fact_id = {expr} "
            "UNION ALL "
            "SELECT rc1.corpus_id, rc1.audience, rc1.corpus_file_id FROM claims rc1 JOIN edges e1 ON e1.id = rc1.edge_id "
            f"WHERE (e1.src = {expr} OR e1.dst = {expr}) AND NOT EXISTS ("
            "SELECT 1 FROM corrections co1 WHERE co1.subject_kind = 'edge' AND co1.subject_id = e1.id "
            "AND co1.verdict IN ('wrong', 'restricted')))"
        )
        if self.all_evidence:
            has_vis = (
                f"(EXISTS (SELECT 1 FROM {relevant} rc) AND NOT EXISTS (SELECT 1 FROM {relevant} rc WHERE NOT ({vis})))"
            )
        else:
            has_vis = f"EXISTS (SELECT 1 FROM {relevant} rc WHERE {vis})"
        revealed = self.revealed_with_evidence(
            "EXISTS (SELECT 1 FROM corrections cr WHERE cr.subject_kind = 'fact' "
            f"AND cr.subject_id = {expr} AND cr.verdict = 'revealed')",
            f"rv.fact_id = {expr}",
        )
        return Sql(
            "(NOT EXISTS (SELECT 1 FROM corrections cw WHERE cw.subject_kind = 'fact' "
            f"AND cw.subject_id = {expr} AND cw.verdict IN ('wrong', 'restricted')) "
            f"AND ({revealed} OR {has_vis}))",
            dict(vis.params),
        )

    def readable_claims_estimate(self) -> float | None:
        readable = self.accessible_collection_ids
        if readable is None:
            return None
        params: dict[str, Any] = {"rs_readable": sorted(readable)}
        claims = self._execute(_READABLE_CLAIMS, params)[0][0]
        if claims is None or not self.sp_active:
            return None if claims is None else float(claims)
        per_file = self._execute(_CLAIMS_PER_FILE, params)[0][0]
        if per_file is None:
            return 0.0
        files = self._execute(_UNBOUND_FILE_COUNT, params)[0][0]
        if self.readable_sets.set_ids:
            bound, bound_params = bound_file_count_sql(self.readable_sets, "rs_readable")
            files += self._execute(sa.text(bound), {**params, **bound_params})[0][0]
        return float(files) * float(per_file)

    def search_evidence(self, vis_ec: Sql, node_type: str | None, filtered: bool) -> tuple[AnyEvidenceSql, bool]:
        narrowed = filtered and self.narrows_filtered_search(node_type)
        evidence = self.any_evidence_sql(vis_ec, unbounded=True) if narrowed else self.any_evidence_sql(vis_ec)
        return evidence, narrowed

    def narrows_filtered_search(self, node_type: str | None) -> bool:
        if self.all_evidence:
            return False
        if node_type is None:
            return True
        readable_claims = self.readable_claims_estimate()
        if readable_claims is None or readable_claims >= FILTER_NARROWING_MIN_CLAIMS:
            return True
        nodes = self._execute(_TYPE_NODES_UP_TO, {"type": node_type, "cap": FILTER_NARROWING_MIN_NODES})[0][0]
        return nodes >= FILTER_NARROWING_MIN_NODES

    def search_candidates(
        self, filter_count: int, withheld_sql: str, narrowed: bool, exact_indexes: tuple[int, ...] = ()
    ) -> tuple[Sql, Sql]:
        if filter_count:
            if not narrowed:
                return Sql("nodes"), Sql(withheld_sql)
            return Sql("nodes"), self._filter_value_narrowing(withheld_sql, exact_indexes)
        return self._search_node_source(), self.node_visible("f.id")

    def _filter_value_narrowing(self, withheld_sql: str, exact_indexes: tuple[int, ...]) -> Sql:
        clauses = [withheld_sql]
        params: dict[str, Any] = {}
        for i in exact_indexes:
            readable_value = self.claim_visible(f"fc{i}")
            params.update(readable_value.params)
            clauses.append(
                f"EXISTS (SELECT 1 FROM claims fc{i} WHERE fc{i}.fact_id = f.id "
                f"AND fc{i}.attrs -> :fkey{i} = CAST(:fval{i} AS JSONB) "
                f"AND (f.id IN (SELECT subject_id FROM revealed_ids) OR {readable_value}))"
            )
        return Sql(" AND ".join(clauses), params)

    def _search_node_source(self) -> Sql:
        superset = self.readable_subject_superset()
        readable_claims = None if superset is None else self.readable_claims_estimate()
        narrowed = superset is not None and readable_claims is not None and readable_claims <= SUPERSET_MAX_CLAIMS
        logger.debug(
            "graph search: %s candidates, readable claims estimate %s",
            "narrowed" if narrowed else "walked",
            readable_claims,
        )
        if not narrowed or superset is None:
            return Sql("nodes")
        return Sql(
            "(SELECT n.id, n.type FROM nodes n WHERE n.id IN"
            f" ({superset}) AND (CAST(:type AS TEXT) IS NULL OR n.type = :type) ORDER BY n.id OFFSET 0)",
            superset.params,
        )

    def readable_subject_superset(self) -> Sql | None:
        readable = self.accessible_collection_ids
        if readable is None:
            return None
        reads = self._anchor_reads
        params: dict[str, Any] = {"rs_superset_readable": sorted(readable)}
        in_readable = "sc.corpus_id = ANY(:rs_superset_readable)"
        wheres: list[str] = []
        if self.sp_active:
            wheres.append(
                f"{in_readable} AND sc.corpus_file_id = ANY(ARRAY(SELECT sf.id FROM corpus_files sf"
                " WHERE sf.corpus_id = ANY(:rs_superset_readable) AND sf.sp_origin <> 'sharepoint'))"
            )
            wheres.append(
                f"{in_readable} AND sc.corpus_file_id = ANY(ARRAY(SELECT sf.id FROM corpus_files sf"
                " WHERE NOT (sf.corpus_id = ANY(:rs_superset_readable)) AND sf.sp_origin <> 'sharepoint'"
                " AND EXISTS (SELECT 1 FROM claims mc WHERE mc.corpus_file_id = sf.id"
                " AND mc.corpus_id = ANY(:rs_superset_readable) OFFSET 0)))"
            )
            if self.readable_sets.set_ids:
                bound, bound_params = bound_file_ids_sql(self.readable_sets)
                params.update(bound_params)
                wheres.append(f"{in_readable} AND sc.corpus_file_id = ANY(ARRAY({bound}))")
        else:
            wheres.append(in_readable)
        if reads.file_ids:
            params["rs_superset_anchor_files"] = sorted(reads.file_ids)
            wheres.append("sc.corpus_file_id = ANY(:rs_superset_anchor_files)")
        if reads.all_collections:
            params["rs_superset_anchor_all"] = sorted(reads.all_collections)
            wheres.append("sc.corpus_id = ANY(:rs_superset_anchor_all)")
        parts = [
            f"SELECT unnest(ARRAY[sc.fact_id, se.src, se.dst]) FROM claims sc LEFT JOIN edges se ON se.id = sc.edge_id WHERE {where}"
            for where in wheres
        ]
        parts.append("SELECT subject_id FROM corrections WHERE subject_kind = 'fact' AND verdict = 'revealed'")
        return Sql(f"SELECT id FROM ({' UNION '.join(parts)}) superset_ids(id) WHERE id IS NOT NULL", params)

    def node_candidates(self) -> Sql | None:
        readable = self.accessible_collection_ids
        if readable is None:
            return None
        reads = self._anchor_reads
        rule = self.claim_visible("nc")
        params: dict[str, Any] = {
            **rule.params,
            "rs_readable": sorted(readable),
            "rs_anchor_all": sorted(reads.all_collections),
        }
        parts = [
            "SELECT fact_id AS id FROM node_collection_membership"
            " WHERE (corpus_id = ANY(:rs_readable) OR corpus_id = ANY(:rs_anchor_all))"
            " AND EXISTS (SELECT 1 FROM graph_collection_stats)",
            "SELECT unnest(ARRAY[e.src, e.dst]) FROM edge_collection_membership em JOIN edges e ON e.id = em.edge_id"
            " WHERE (em.corpus_id = ANY(:rs_readable) OR em.corpus_id = ANY(:rs_anchor_all))"
            " AND EXISTS (SELECT 1 FROM graph_collection_stats)",
            "SELECT unnest(ARRAY[nc.fact_id, e.src, e.dst]) FROM claims nc LEFT JOIN edges e ON e.id = nc.edge_id"
            f" WHERE {rule} AND NOT EXISTS (SELECT 1 FROM graph_collection_stats)",
            "SELECT subject_id FROM corrections WHERE subject_kind = 'fact' AND verdict = 'revealed'",
        ]
        if reads.file_ids:
            params["rs_anchor_files"] = sorted(reads.file_ids)
            parts.append(
                "SELECT unnest(ARRAY[nc.fact_id, e.src, e.dst]) FROM claims nc LEFT JOIN edges e ON e.id = nc.edge_id"
                " WHERE nc.corpus_file_id = ANY(:rs_anchor_files)"
            )
        return Sql(f"SELECT id FROM ({' UNION '.join(parts)}) nc_ids WHERE id IS NOT NULL", params)

    def edges_with_second_hop_candidates(
        self,
        edge_type: str,
        src_id: str | None,
        dst_id: str | None,
        *,
        via_type: str,
        from_side: str,
        far_id: str | None,
    ) -> Sql:
        if far_id and not (src_id or dst_id):
            reached = second_hops_at_far(via_type, far_id)
            first = self.edges_of_type_candidates(edge_type, None, None)
            first = Sql(
                f"{first} AND e.{from_side} IN (SELECT r.near FROM ({reached}) r)", merge_params(first, reached)
            )
            return Sql(f"{first} UNION SELECT r.id FROM ({reached}) r", first.params)
        first = self.edges_of_type_candidates(edge_type, src_id, dst_id)
        second = second_hops_at(edges_of_type(edge_type, src_id, dst_id), via_type, from_side, far_id)
        return Sql(f"{first} UNION {second}", merge_params(first, second))

    def edges_of_type_candidates(self, edge_type: str, src_id: str | None, dst_id: str | None) -> Sql:
        pin = edges_of_type(edge_type, src_id, dst_id)
        narrowing = self._edge_narrowing("e.id")
        if narrowing is None:
            return pin
        return Sql(f"{pin} AND {narrowing}", merge_params(pin, narrowing))

    def _edge_narrowing(self, column: str) -> Sql | None:
        readable = self.accessible_collection_ids
        if readable is None:
            return None
        reads = self._anchor_reads
        rule = self.claim_visible("nc")
        params: dict[str, Any] = {
            **rule.params,
            "rs_readable": sorted(readable),
            "rs_anchor_all": sorted(reads.all_collections),
        }
        parts = [
            "SELECT edge_id FROM edge_collection_membership"
            " WHERE (corpus_id = ANY(:rs_readable) OR corpus_id = ANY(:rs_anchor_all))"
            " AND EXISTS (SELECT 1 FROM graph_collection_stats)",
            f"SELECT nc.edge_id FROM claims nc WHERE nc.edge_id IS NOT NULL AND {rule}"
            " AND NOT EXISTS (SELECT 1 FROM graph_collection_stats)",
            "SELECT subject_id FROM corrections WHERE subject_kind = 'edge' AND verdict = 'revealed'",
        ]
        if reads.file_ids:
            params["rs_anchor_files"] = sorted(reads.file_ids)
            parts.append(
                "SELECT nc.edge_id FROM claims nc WHERE nc.edge_id IS NOT NULL AND nc.corpus_file_id = ANY(:rs_anchor_files)"
            )
        return Sql(f"{column} IN ({' UNION '.join(parts)})", params)

    def nodes_of_type_candidates(self, node_type_bind: str) -> Sql:
        candidates = self.node_candidates()
        if candidates is None:
            return Sql(f"SELECT f.id FROM nodes f WHERE f.type = :{node_type_bind}")
        return Sql(
            f"SELECT f.id FROM nodes f JOIN ({candidates}) cand ON cand.id = f.id WHERE f.type = :{node_type_bind}",
            candidates.params,
        )

    def attribute_claims(
        self,
        *,
        kind: str,
        subjects: str,
        attr_bind: str | None,
        period_clause: str,
        provisional: Sql | None = None,
        with_claim_id: bool = False,
    ) -> Sql:
        column = "fact_id" if kind == "fact" else "edge_id"
        vis = self.claim_visible("c")
        best_variant = self.best_variant("c")
        revealed_or = self.revealed_or(
            f"c.{column} IN (SELECT subject_id FROM corrections WHERE subject_kind = '{kind}' AND verdict = 'revealed')",
            "c",
        )
        status = f", {provisional} AS provisional" if provisional is not None else ""
        value = f"c.attrs -> :{attr_bind}" if attr_bind else "NULL::jsonb"
        present = f"jsonb_typeof(c.attrs -> :{attr_bind}) <> 'null'" if attr_bind else "TRUE"
        return Sql(
            f"SELECT c.{column} AS subject_id{', c.id AS claim_id' if with_claim_id else ''}, {value} AS val{status}"
            f" FROM claims c JOIN ({subjects}) s ON s.subject_id = c.{column}"
            f" WHERE {present}{period_clause}"
            f" AND ({revealed_or} OR (({vis}) AND {best_variant}))",
            merge_params(vis, best_variant, *([provisional] if provisional is not None else [])),
        )

    def readable_alias_names(self, expr: str) -> Sql:
        readable = self.alias_visible(
            "fa",
            "fa.fact_id IN (SELECT subject_id FROM corrections WHERE subject_kind = 'fact' AND verdict = 'revealed')",
        )
        return Sql(
            f"(SELECT jsonb_agg(fa.natural_key ORDER BY fa.natural_key) FROM node_aliases fa"
            f" WHERE fa.fact_id = {expr} AND {readable})",
            readable.params,
        )

    def edge_endpoint_evidence(self, alias: str, *, all_evidence: bool, candidates: str | None = None) -> Sql:
        rule = self.claim_visible("ec")
        source = (
            "claims ec JOIN edges e ON e.id = ec.edge_id CROSS JOIN LATERAL (VALUES (e.src), (e.dst)) AS ends(subject_id)"
            if candidates is None
            else f"{candidates} ends JOIN edges e ON (e.src = ends.subject_id OR e.dst = ends.subject_id)"
            " JOIN claims ec ON ec.edge_id = e.id"
        )
        flags = (
            f"bool_or({rule.text}) AS any_readable, bool_and({rule.text}) AS all_readable"
            if all_evidence
            else "TRUE AS any_readable, TRUE AS all_readable"
        )
        return Sql(
            f"(SELECT ends.subject_id, {flags} FROM {source}"
            f" WHERE {_and('TRUE' if all_evidence else rule.text, 'ec.edge_id IS NOT NULL')}"
            " AND NOT EXISTS (SELECT 1 FROM corrections co WHERE co.subject_kind = 'edge'"
            " AND co.subject_id = e.id AND co.verdict IN ('wrong', 'restricted'))"
            f" GROUP BY ends.subject_id) AS {alias}",
            dict(rule.params),
        )

    edge_endpoints_kept: ClassVar[str] = f"e.src NOT IN ({_WITHHELD_FACT_IDS}) AND e.dst NOT IN ({_WITHHELD_FACT_IDS})"

    @property
    def counts_set_based(self) -> bool:
        return self.sp_active and not self.unrestricted and not self.all_evidence

    def _readable_edges(self) -> Sql:
        rule = self.claim_visible("c")
        return Sql(
            "withheld_edges AS (SELECT subject_id FROM corrections WHERE subject_kind = 'edge'"
            " AND verdict IN ('wrong', 'restricted')),"
            " readable_edges AS MATERIALIZED (SELECT DISTINCT c.edge_id FROM claims c"
            f" WHERE c.edge_id IS NOT NULL AND {rule.text}"
            " AND c.edge_id NOT IN (SELECT subject_id FROM withheld_edges))",
            dict(rule.params),
        )

    def visible_edges_cte(self) -> Sql:
        readable = self._readable_edges()
        revealed = self.revealed_with_evidence("TRUE", "rv.edge_id = r.subject_id")
        return Sql(
            f"{readable.text},"
            " edge_revealed_ids AS (SELECT subject_id FROM corrections WHERE subject_kind = 'edge' AND verdict = 'revealed'),"
            " edge_visible AS MATERIALIZED (SELECT edge_id AS subject_id FROM readable_edges"
            " UNION SELECT r.subject_id FROM edge_revealed_ids r"
            " WHERE r.subject_id NOT IN (SELECT subject_id FROM withheld_edges)"
            f" AND EXISTS (SELECT 1 FROM claims rc WHERE rc.edge_id = r.subject_id) AND {revealed})",
            dict(readable.params),
        )

    def visible_nodes_cte(self, types_bind: str | None = None) -> Sql:
        readable = self._readable_edges()
        membership = self.acl_membership_visible("m")
        audience = self.audience_claims_visible("ac")
        anchored = self.anchored_claims_visible("an")
        revealed = self.revealed_with_evidence("TRUE", "rv.fact_id = r.subject_id")
        typed = "" if types_bind is None else " AND {} IN (SELECT id FROM typed_nodes)"
        anchored_union = (
            ""
            if anchored.text == "FALSE"
            else f" UNION SELECT an.fact_id FROM claims an WHERE an.fact_id IS NOT NULL AND {anchored.text}"
            + typed.format("an.fact_id")
        )
        typed_cte = (
            ""
            if types_bind is None
            else f" typed_nodes AS MATERIALIZED (SELECT id FROM nodes WHERE type = ANY({types_bind})),"
        )
        return Sql(
            f"{readable.text},{typed_cte}"
            " withheld_nodes AS (SELECT subject_id FROM corrections WHERE subject_kind = 'fact'"
            " AND verdict IN ('wrong', 'restricted')),"
            " revealed_ids AS (SELECT subject_id FROM corrections WHERE subject_kind = 'fact' AND verdict = 'revealed'),"
            " evidenced AS ("
            "SELECT x.subject_id FROM readable_edges r JOIN edges e ON e.id = r.edge_id"
            f" CROSS JOIN LATERAL (VALUES (e.src), (e.dst)) AS x(subject_id) WHERE TRUE{typed.format('x.subject_id')}"
            f" UNION SELECT m.fact_id FROM node_collection_acl_membership m WHERE {membership.text}{typed.format('m.fact_id')}"
            f" UNION SELECT ac.fact_id FROM claims ac WHERE ac.fact_id IS NOT NULL AND {audience.text}{typed.format('ac.fact_id')}"
            f"{anchored_union}"
            f" UNION SELECT r.subject_id FROM revealed_ids r WHERE {revealed}{typed.format('r.subject_id')}),"
            " visible AS MATERIALIZED (SELECT ev.subject_id,"
            " (ev.subject_id IN (SELECT subject_id FROM revealed_ids)) AS is_revealed FROM evidenced ev"
            " WHERE ev.subject_id NOT IN (SELECT subject_id FROM withheld_nodes) AND ("
            "(EXISTS (SELECT 1 FROM node_collection_membership n WHERE n.fact_id = ev.subject_id)"
            " AND EXISTS (SELECT 1 FROM graph_collection_stats))"
            " OR (EXISTS (SELECT 1 FROM claims nc WHERE nc.fact_id = ev.subject_id)"
            " AND NOT EXISTS (SELECT 1 FROM graph_collection_stats))))",
            merge_params(readable, membership, audience, anchored),
        )

    def ranked_facets(self, visible: Sql) -> Sql:
        claims = self.claim_visible("c")
        alias = self.alias_visible("fa", "fa.fact_id IN (SELECT subject_id FROM revealed_ids)")
        return Sql(
            f"WITH {visible},"
            " readable_claims AS (SELECT c.fact_id, c.corpus_file_id FROM claims c"
            f" JOIN visible v ON v.subject_id = c.fact_id WHERE {claims.text}),"
            " counted AS (SELECT f.type AS type, v.subject_id AS subject_id, COUNT(DISTINCT rc.corpus_file_id) AS n"
            " FROM visible v JOIN nodes f ON f.id = v.subject_id LEFT JOIN readable_claims rc ON rc.fact_id = v.subject_id"
            " WHERE f.type = ANY(:types) GROUP BY f.type, v.subject_id),"
            " top AS MATERIALIZED (SELECT type, subject_id, n FROM (SELECT counted.*,"
            " row_number() OVER (PARTITION BY type ORDER BY n DESC, subject_id) AS rk FROM counted) ranked"
            " WHERE rk <= :limit_per_type),"
            " labels AS (SELECT fa.fact_id, MIN(fa.natural_key) AS label FROM node_aliases fa"
            f" WHERE fa.fact_id IN (SELECT subject_id FROM top) AND {alias.text} GROUP BY fa.fact_id)"
            " SELECT t.type, t.subject_id, l.label, t.n FROM top t LEFT JOIN labels l ON l.fact_id = t.subject_id"
            " ORDER BY t.type, t.n DESC, t.subject_id",
            merge_params(visible, claims, alias),
        )

    def audience_claims_visible(self, alias: str) -> Sql:
        corpora = sorted((self.accessible_collection_ids or frozenset()) & self._audience_corpora)
        if not corpora:
            return Sql("FALSE")
        rule = self.claim_visible(alias)
        return Sql(
            f"{alias}.corpus_id = ANY(:rs_audience_corpora) AND {rule.text}",
            {**rule.params, "rs_audience_corpora": corpora},
        )

    @cached_property
    def _tiered_readable_collections(self) -> frozenset[str]:
        readable = self.accessible_collection_ids
        if not readable:
            return frozenset()
        from src.audience_classes import tiered_collection_ids

        query = sa.text(
            "SELECT c.id FROM unnest(CAST(:rs_candidates AS text[])) AS c(id) "
            "WHERE EXISTS (SELECT 1 FROM claims tc WHERE tc.corpus_id = c.id AND tc.audience IS NOT NULL)"
        )
        tagged = frozenset(row[0] for row in self._execute(query, {"rs_candidates": sorted(readable)}))
        return (readable & tiered_collection_ids()) | tagged

    def collection_membership_visible(self, alias: str) -> Sql:
        readable = self.accessible_collection_ids
        if readable is None:
            return _TRUE if self._anchor_reads.every_kind_all else Sql(not_anchor_sql(f"{alias}.corpus_id"))
        return Sql(
            f"{alias}.corpus_id = ANY(:rs_untiered_collections)",
            {"rs_untiered_collections": sorted(readable - self._tiered_readable_collections)},
        )

    def tiered_collection_claims(self, alias: str) -> Sql:
        tiered = self._tiered_readable_collections
        if not tiered:
            return Sql("FALSE")
        return Sql(f"{alias}.corpus_id = ANY(:rs_tiered_collections)", {"rs_tiered_collections": sorted(tiered)})

    def facet_labels(self, fact_ids_where: str) -> Sql:
        rule = self.alias_visible(
            "node_aliases",
            "EXISTS (SELECT 1 FROM corrections fr WHERE fr.subject_kind = 'fact'"
            " AND fr.subject_id = node_aliases.fact_id AND fr.verdict = 'revealed')",
        )
        return Sql(
            "SELECT fact_id, MIN(natural_key) AS label FROM node_aliases "
            f"WHERE {_and(fact_ids_where, rule.text)} GROUP BY fact_id",
            dict(rule.params),
        )

    def facet_withheld(self, fact_col: str) -> Sql:
        return Sql(
            "NOT EXISTS (SELECT 1 FROM corrections fw WHERE fw.subject_kind = 'fact'"
            f" AND fw.subject_id = {fact_col} AND fw.verdict IN ('wrong', 'restricted'))"
        )

    def revealed_with_evidence(self, revealed_expr: str, claim_filter: str) -> str:
        sp_part = self.revealed_claim_visible("rv")
        if sp_part.text == "TRUE":
            return revealed_expr
        return f"({revealed_expr} AND EXISTS (SELECT 1 FROM claims rv WHERE {claim_filter} AND {sp_part}))"

    def revealed_or(self, revealed_expr: str, alias: str) -> str:
        sp_part = self.revealed_claim_visible(alias)
        return revealed_expr if sp_part.text == "TRUE" else f"({revealed_expr} AND {sp_part})"

    def file_visible(self, alias: str) -> Sql:
        managed = self._managed_file_rule(f"{alias}.corpus_id", f"{alias}.id")
        if not self.sp_active:
            return managed
        bound = self._bound_file(f"{alias}.id")
        ordinary = f"{alias}.sp_origin <> 'sharepoint'"
        sp_rule = ordinary if bound.text == "FALSE" else f"({ordinary} OR {bound.text})"
        return Sql(_and(sp_rule, managed.text), merge_params(bound, managed))

    def sp_allows_file(self, file_id: str, conn: Any = None, *, revision: str | None = None) -> bool:
        return file_id in self.sp_readable_file_ids([file_id], conn, revision=revision)

    def sp_readable_file_ids(self, file_ids: list[str], conn: Any = None, *, revision: str | None = None) -> set[str]:
        if not file_ids or (not self.sp_active and not self.managed_documents):
            return set(file_ids)
        rule = self.file_visible("f")
        revision_guard = "AND f.sha256 = :rs_file_revision" if revision is not None else ""
        query = sa.text(
            f"SELECT f.id FROM corpus_files f WHERE f.id = ANY(:rs_requested_files) {revision_guard} AND {rule.text}"
        )
        params = {**rule.params, "rs_requested_files": file_ids, "rs_file_revision": revision}
        rows = conn.execute(query, params).all() if conn is not None else self._execute(query, params)
        return {row[0] for row in rows}

    def sharepoint_claim_files(self, node_ids: list[str], edge_ids: list[str]) -> list[tuple[str, str]]:
        if not node_ids and not edge_ids:
            return []
        claims = self.readable_claims("c")
        protected = (
            "(f.sp_origin = 'sharepoint' OR EXISTS ("
            "SELECT 1 FROM document_source_collections dsc WHERE dsc.collection_id = f.corpus_id))"
            if self.managed_documents
            else "f.sp_origin = 'sharepoint'"
        )
        query = sa.text(
            f"SELECT DISTINCT f.id, f.sha256 FROM {claims.text} JOIN corpus_files f ON f.id = c.corpus_file_id "
            f"WHERE {protected} AND f.sha256 IS NOT NULL "
            "AND (c.fact_id = ANY(:rs_node_ids) OR c.edge_id = ANY(:rs_edge_ids))"
        )
        params = {**claims.params, "rs_node_ids": sorted(set(node_ids)), "rs_edge_ids": sorted(set(edge_ids))}
        return [(row[0], row[1]) for row in self._execute(query, params)]


def _with_prepared_anchors(read: Callable[..., Any]) -> Callable[..., Any]:
    position = list(inspect.signature(read).parameters).index("scope")

    @functools.wraps(read)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        scope = kwargs["scope"] if "scope" in kwargs else args[position] if len(args) > position else None
        if not isinstance(scope, ReadScope):
            return read(*args, **kwargs)
        scope.prepare_source_anchors()
        with scope.pinned_managed_reads():
            return read(*args, **kwargs)

    return wrapper


def prepares_source_anchors(cls: type) -> type:
    for name, member in list(vars(cls).items()):
        if name.startswith("_") or not inspect.isfunction(member):
            continue
        if "scope" in inspect.signature(member).parameters:
            setattr(cls, name, _with_prepared_anchors(member))
    return cls


def sp_enforced_now() -> bool:
    from src.repositories import use_pg

    return read_model.current() == "document" and use_pg()


def _build(principal: Any, conn: Any, bypass: bool | LazyFlag) -> ReadScope:
    from src.repositories import use_pg

    caller = resolve_human_caller(principal)
    return ReadScope(
        principal=principal,
        reader=SharePointReader(caller) if caller is not None else None,
        sp_enforced=sp_enforced_now(),
        bypass=bypass,
        conn=conn,
        anchors=SourceAnchorGate(principal, conn) if use_pg() else None,
        managed_documents=use_pg(),
    )


def read_scope_for_management(principal: Any, conn: Any = None) -> ReadScope:
    return dataclasses.replace(read_scope_for_request(principal, conn), managing=True)


def read_scope_for_user(user: Any, conn: Any = None) -> ReadScope:
    return _build(user, conn, bypass=False)


def read_scope_for_request(principal: Any, conn: Any = None) -> ReadScope:
    from src.access_policy import is_admin_bypass

    explicit_all = isinstance(principal, dict) and principal.get("credential_surface") == "all"
    if not explicit_all:
        return _build(principal, conn, bypass=False)
    return _build(principal, conn, bypass=LazyFlag(lambda: is_admin_bypass(principal)))


def file_count_scope(user: Any, conn: Any = None, readable: Any = _UNKNOWN) -> ReadScope | None:
    scope = read_scope_for_user(user, conn)
    if not scope.sp_enforced and not scope.managed_documents:
        return None
    if readable is _UNKNOWN:
        return scope
    return dataclasses.replace(scope, known_readable=readable)
