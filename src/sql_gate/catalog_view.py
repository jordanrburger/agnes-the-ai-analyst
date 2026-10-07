from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from src.sql_gate.parse import RelationRef

Place = Literal["default", "extract", "remote", "system", "file", "unknown"]
_SYSTEM_SCHEMAS = frozenset({"information_schema", "pg_catalog"})
_SYSTEM_NAME_PREFIXES = ("duckdb_", "sqlite_", "pragma_")
_FILE_LIKE = re.compile(r"[./\\:*?]")


@dataclass(frozen=True)
class CatalogView:
    default_catalog: str
    default_schemas: frozenset[str]
    relations: frozenset[tuple[str, str, str]]
    catalogs: Mapping[str, str]
    temp_names: frozenset[str]

    @classmethod
    def from_connection(cls, conn, *, extra_default_names: Iterable[str]) -> CatalogView:
        from src.db import local_relations

        default_catalog = str(conn.execute("SELECT current_database()").fetchone()[0]).lower()
        databases = conn.execute("SELECT lower(database_name), type, internal FROM duckdb_databases()").fetchall()
        catalogs: dict[str, str] = {}
        for name, kind, internal in databases:
            if name == default_catalog:
                catalogs[name] = "default"
            elif internal or name in {"system", "temp"}:
                catalogs[name] = "system"
            elif kind == "duckdb":
                catalogs[name] = "extract"
            else:
                catalogs[name] = "remote"
        listed = local_relations(conn)
        relations = {(c, s, n) for (c, s, n, _kind) in listed}
        relations |= {(default_catalog, "main", name.lower()) for name in extra_default_names if name}
        schemas = {s for (c, s, _n, _k) in listed if c == default_catalog} | {"main"}
        temp_names = frozenset({"_agnes_local_views"})
        return cls(default_catalog, frozenset(schemas), frozenset(relations), catalogs, temp_names)


@dataclass(frozen=True)
class ResolvedRelation:
    ref: RelationRef
    catalog: str
    schema: str
    name: str
    place: Place


def _place_in(view: CatalogView, catalog: str, schema: str, name: str) -> Place:
    kind = view.catalogs.get(catalog)
    if kind is None:
        return "unknown"
    if kind == "system" or schema in _SYSTEM_SCHEMAS or name.startswith(_SYSTEM_NAME_PREFIXES):
        return "system"
    if kind == "default":
        return "default" if (catalog, schema, name) in view.relations else "unknown"
    if kind in ("extract", "remote"):
        return kind
    return "unknown"


def resolve(ref: RelationRef, view: CatalogView) -> ResolvedRelation:
    catalog, schema, name = ref.catalog, ref.schema, ref.name
    if not catalog and not schema:
        if _FILE_LIKE.search(name):
            return ResolvedRelation(ref, "", "", name, "file")
        if name in view.temp_names or name.startswith(_SYSTEM_NAME_PREFIXES):
            return ResolvedRelation(ref, "temp", "main", name, "system")
        place = _place_in(view, view.default_catalog, "main", name)
        return ResolvedRelation(ref, view.default_catalog, "main", name, place)
    if not catalog:
        is_schema = schema in view.default_schemas or schema in _SYSTEM_SCHEMAS
        if is_schema and schema in view.catalogs:
            return ResolvedRelation(ref, view.default_catalog, schema, name, "unknown")
        if is_schema:
            place = _place_in(view, view.default_catalog, schema, name)
            return ResolvedRelation(ref, view.default_catalog, schema, name, place)
        return ResolvedRelation(ref, schema, "main", name, _place_in(view, schema, "main", name))
    return ResolvedRelation(ref, catalog, schema, name, _place_in(view, catalog, schema, name))
