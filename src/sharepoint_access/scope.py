from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

import sqlalchemy as sa

from app.auth.human_caller import HumanCaller, resolve_human_caller
from src.sharepoint_access import read_model
from src.sharepoint_access.predicate import (
    NO_SETS,
    ReadableSets,
    bound_file_exists_sql,
    bound_file_ids_sql,
    bound_file_left_join_sql,
)

MAX_FILE_ID_ARRAY = 100_000


_UNKNOWN = object()


@dataclass(frozen=True)
class Sql:
    text: str
    params: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.text


_TRUE = Sql("TRUE")


def merge_params(*parts: Sql) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for part in parts:
        merged.update(part.params)
    return merged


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


def _and(*clauses: str) -> str:
    kept = [c for c in clauses if c != "TRUE"]
    if not kept:
        return "TRUE"
    return " AND ".join(kept)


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

    @property
    def sp_active(self) -> bool:
        return self.sp_enforced and not self.bypass

    @cached_property
    def _unwidened_collection_ids(self) -> frozenset[str] | None:
        if self.known_readable is _UNKNOWN:
            from app.auth.access import accessible_collection_ids

            ids = accessible_collection_ids(self.principal, self.conn)
        else:
            ids = self.known_readable
        if ids is None:
            return None if self.narrow_to is None else frozenset(self.narrow_to)
        base = frozenset(ids)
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
        return base | self.extra_corpora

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
        sp = self._bound_file("f.id")
        query = sa.text(
            f"SELECT c.id FROM ({source}) AS c(id) "
            "WHERE NOT EXISTS (SELECT 1 FROM corpus_files f WHERE f.corpus_id = c.id) "
            "OR EXISTS (SELECT 1 FROM corpus_files f WHERE f.corpus_id = c.id AND f.sp_origin <> 'sharepoint') "
            f"OR EXISTS (SELECT 1 FROM corpus_files f WHERE f.corpus_id = c.id AND {sp.text})"
        )
        params = {**sp.params, "rs_candidates": sorted(candidates or ())}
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
    def unrestricted(self) -> bool:
        return self.accessible_collection_ids is None and not self.sp_active

    def admin_fast_path(self, caller_is_admin: bool) -> bool:
        return caller_is_admin and (not self.sp_enforced or self.unrestricted)

    @property
    def membership_shortcuts_valid(self) -> bool:
        return not self.sp_active

    @property
    def cache_key(self) -> tuple[Any, ...]:
        readable = self.accessible_collection_ids
        return (
            None if readable is None else tuple(sorted(readable)),
            tuple(sorted(self.audience_pairs)),
            tuple(sorted(self.tiered_hidden)),
            self.sp_enforced,
            bool(self.bypass),
            self.readable_sets.digest if self.sp_active else None,
        )

    def narrowed(self, corpus_ids) -> ReadScope:
        wanted = frozenset(corpus_ids)
        narrow = wanted if self.narrow_to is None else self.narrow_to & wanted
        return dataclasses.replace(self, narrow_to=narrow, extra_corpora=self.extra_corpora & narrow)

    def widened_by_file_grant(self, corpus_id: str) -> ReadScope:
        return dataclasses.replace(self, extra_corpora=self.extra_corpora | {corpus_id})

    def can_read_corpus(self, corpus_id: str) -> bool:
        readable = self.accessible_collection_ids
        return readable is None or corpus_id in readable

    def can_open_folder(self, corpus_id: str, *_args: Any, **_kwargs: Any) -> bool:
        return self.can_read_corpus(corpus_id)

    def _collection_clause(self, column: str) -> Sql:
        readable = self.accessible_collection_ids
        if readable is None:
            return _TRUE
        return Sql(f"{column} = ANY(:rs_readable)", {"rs_readable": sorted(readable)})

    def _claim_rule(self, alias: str) -> Sql:
        readable = self.accessible_collection_ids
        parts: list[Sql] = []
        if readable is not None:
            column = f"{alias}.corpus_id"
            audience = f"{alias}.audience"
            parts.append(
                Sql(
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
            )
        parts.append(self.revealed_claim_visible(alias))
        text = _and(*(p.text for p in parts))
        return Sql(text, merge_params(*parts))

    @cached_property
    def readable_file_ids(self) -> tuple[str, ...] | None:
        if not self.sp_active:
            return None
        readable = self._unwidened_collection_ids
        collection = "" if readable is None else " AND corpus_id = ANY(:rs_readable)"
        parts = [f"SELECT id FROM corpus_files WHERE sp_origin <> 'sharepoint'{collection}"]
        params: dict[str, Any] = {"rs_limit": MAX_FILE_ID_ARRAY + 1}
        if readable is not None:
            params["rs_readable"] = sorted(readable | self.extra_corpora)
        if self.readable_sets.set_ids:
            text, bound_params = bound_file_ids_sql(self.readable_sets)
            parts.append(text)
            params.update(bound_params)
        query = sa.text(f"SELECT id FROM ({' UNION ALL '.join(parts)}) AS rs_ids(id) LIMIT :rs_limit")
        ids = tuple(row[0] for row in self._execute(query, params))
        return None if len(ids) > MAX_FILE_ID_ARRAY else ids

    def readable_files(self, alias: str) -> Sql:
        collection = self._collection_clause("rs_i.corpus_id")
        if self.sp_active:
            ids = self.readable_file_ids
            if ids is not None:
                where = _and(collection.text, "rs_i.id = ANY(:rs_file_ids)")
                params = {**collection.params, "rs_file_ids": list(ids)}
                return Sql(f"(SELECT * FROM corpus_files rs_i WHERE {where}) AS {alias}", params)
            join, join_params = bound_file_left_join_sql("rs_i.id", self.readable_sets)
            where = _and(collection.text, "(rs_i.sp_origin <> 'sharepoint' OR rs_b.corpus_file_id IS NOT NULL)")
            return Sql(
                f"(SELECT rs_i.* FROM corpus_files rs_i {join} WHERE {where}) AS {alias}",
                {**collection.params, **join_params},
            )
        if collection.text == "TRUE":
            return Sql(f"(SELECT * FROM corpus_files) AS {alias}")
        return Sql(f"(SELECT * FROM corpus_files rs_i WHERE {collection.text}) AS {alias}", dict(collection.params))

    def readable_chunks(self, alias: str) -> Sql:
        collection = self._collection_clause("rs_i.corpus_id")
        withheld = self._text_withheld_clause("rs_i.corpus_id")
        if self.sp_active:
            ids = self.readable_file_ids
            if ids is None:
                return self._lateral_chunks(alias, collection, withheld)
            where = _and(collection.text, "rs_i.file_id = ANY(:rs_file_ids)", withheld.text)
            params = {**merge_params(collection, withheld), "rs_file_ids": list(ids)}
            return Sql(f"(SELECT * FROM corpus_chunks rs_i WHERE {where}) AS {alias}", params)
        where = _and(collection.text, withheld.text)
        if where == "TRUE":
            return Sql(f"(SELECT * FROM corpus_chunks) AS {alias}")
        return Sql(f"(SELECT * FROM corpus_chunks rs_i WHERE {where}) AS {alias}", merge_params(collection, withheld))

    def _lateral_chunks(self, alias: str, collection: Sql, withheld: Sql) -> Sql:
        join, params = bound_file_left_join_sql("rs_f.id", self.readable_sets)
        where = _and(collection.text, withheld.text)
        return Sql(
            "(SELECT rs_i.* FROM corpus_chunks rs_i CROSS JOIN LATERAL (SELECT 1 FROM corpus_files rs_f "
            f"{join} WHERE rs_f.id = rs_i.file_id "
            "AND (rs_f.sp_origin <> 'sharepoint' OR rs_b.corpus_file_id IS NOT NULL) LIMIT 1) AS rs_ok "
            f"WHERE {where}) AS {alias}",
            {**merge_params(collection, withheld), **params},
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

    def readable_claims(self, alias: str) -> Sql:
        rule = self._claim_rule("rs_i")
        if rule.text == "TRUE":
            return Sql(f"(SELECT * FROM claims) AS {alias}")
        return Sql(f"(SELECT * FROM claims rs_i WHERE {rule.text}) AS {alias}", dict(rule.params))

    def claim_visible(self, alias: str) -> Sql:
        return self._claim_rule(alias)

    def revealed_claim_visible(self, alias: str) -> Sql:
        return self._row_file_rule(f"{alias}.corpus_file_id")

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

    def alias_visible(self, alias: str, revealed_expr: str) -> Sql:
        readable = self.accessible_collection_ids
        if not self.sp_active:
            if readable is None:
                return _TRUE
            return Sql(
                f"({revealed_expr} OR EXISTS ("
                "SELECT 1 FROM node_alias_sources s "
                f"WHERE s.type = {alias}.type AND s.natural_key = {alias}.natural_key AND s.corpus_id = ANY(:rs_readable)"
                "))",
                {"rs_readable": sorted(readable)},
            )
        collection = self._collection_clause("s.corpus_id")
        return Sql(
            "EXISTS (SELECT 1 FROM node_alias_sources s "
            f"WHERE s.type = {alias}.type AND s.natural_key = {alias}.natural_key AND {collection.text}"
            " AND NOT EXISTS (SELECT 1 FROM corpus_files sf"
            " WHERE sf.corpus_id = s.corpus_id AND sf.sp_origin = 'sharepoint'))",
            dict(collection.params),
        )

    def file_visible(self, alias: str) -> Sql:
        if not self.sp_active:
            return _TRUE
        bound = self._bound_file(f"{alias}.id")
        if bound.text == "FALSE":
            return Sql(f"{alias}.sp_origin <> 'sharepoint'")
        return Sql(f"({alias}.sp_origin <> 'sharepoint' OR {bound.text})", bound.params)

    def sp_allows_file(self, file_id: str, conn: Any = None) -> bool:
        if not self.sp_active:
            return True
        rule = self.file_visible("f")
        query = sa.text(f"SELECT 1 FROM corpus_files f WHERE f.id = :rs_file_id AND {rule.text}")
        params = {**rule.params, "rs_file_id": file_id}
        if conn is not None:
            return conn.execute(query, params).first() is not None
        return bool(self._execute(query, params))


def sp_enforced_now() -> bool:
    from src.repositories import use_pg

    return read_model.current() == "document" and use_pg()


def _build(principal: Any, conn: Any, bypass: bool | LazyFlag) -> ReadScope:
    caller = resolve_human_caller(principal)
    return ReadScope(
        principal=principal,
        reader=SharePointReader(caller) if caller is not None else None,
        sp_enforced=sp_enforced_now(),
        bypass=bypass,
        conn=conn,
    )


def read_scope_for_user(user: Any, conn: Any = None) -> ReadScope:
    return _build(user, conn, bypass=False)


def read_scope_for_request(principal: Any, conn: Any = None) -> ReadScope:
    from src.access_policy import is_admin_bypass

    explicit_all = isinstance(principal, dict) and principal.get("credential_surface") == "all"
    if not explicit_all:
        return _build(principal, conn, bypass=False)
    return _build(principal, conn, bypass=LazyFlag(lambda: is_admin_bypass(principal)))


def file_count_scope(user: Any, conn: Any = None, readable: Any = _UNKNOWN) -> ReadScope | None:
    if not sp_enforced_now():
        return None
    scope = read_scope_for_user(user, conn)
    if readable is _UNKNOWN:
        return scope
    return dataclasses.replace(scope, known_readable=readable)
