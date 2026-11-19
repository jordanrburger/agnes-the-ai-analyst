from __future__ import annotations

import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from src.db import CatalogSnapshotUnavailable, local_relations
from src.duckdb_conn import _open_duckdb
from src.sql_gate.parse import RelationRef

__all__ = [
    "REMOTE_ENGINE_ALIASES",
    "REMOTE_ENGINE_TYPES",
    "CatalogSnapshotUnavailable",
    "CatalogView",
    "ResolvedRelation",
    "resolve",
]

Place = Literal["default", "extract", "remote", "system", "file", "input", "unknown"]
_SYSTEM_SCHEMAS = frozenset({"information_schema", "pg_catalog"})
_SYSTEM_NAME_PREFIXES = ("duckdb_", "sqlite_", "pragma_")
_FILE_LIKE = re.compile(
    r"[/\\*?\[]|://|\.(?:csv|tsv|parquet|json|ndjson|jsonl|txt|xlsx|arrow|avro|duckdb|db|ddb|sqlite|sqlite3|parq)(?:\.(?:gz|zst))?$",
    re.IGNORECASE,
)
REMOTE_ENGINE_TYPES = frozenset({"bigquery", "keboola", "snowflake", "uc_catalog"})
REMOTE_ENGINE_ALIASES = frozenset({"bq", "sf", "kbc", "dbx"})
_SYSTEM_CATALOGS = frozenset({"system", "temp", "memory"})
_DUCKLAKE_METADATA_PREFIX = "__ducklake_metadata_"
_BUILTIN_NAMES: frozenset[str] | None = None
_BUILTIN_NAMES_LOCK = threading.Lock()


def builtin_relation_names() -> frozenset[str]:
    global _BUILTIN_NAMES
    with _BUILTIN_NAMES_LOCK:
        if _BUILTIN_NAMES is None:
            probe = _open_duckdb(":memory:")
            try:
                rows = probe.execute(
                    "SELECT lower(view_name) FROM duckdb_views() "
                    "WHERE database_name = 'system' AND schema_name IN ('main', 'pg_catalog') "
                    "UNION SELECT lower(table_name) FROM duckdb_tables() "
                    "WHERE database_name = 'system' AND schema_name IN ('main', 'pg_catalog')"
                ).fetchall()
            finally:
                probe.close()
            _BUILTIN_NAMES = frozenset(row[0] for row in rows)
    return _BUILTIN_NAMES


def classify_catalog(name: str, engine_type: str, internal: bool, default_catalog: str) -> str:
    if name == default_catalog:
        return "default"
    if internal or name in _SYSTEM_CATALOGS or name.startswith(_DUCKLAKE_METADATA_PREFIX):
        return "system"
    if engine_type == "duckdb":
        return "extract"
    if engine_type in REMOTE_ENGINE_TYPES:
        return "remote"
    return "unknown"


@dataclass(frozen=True)
class CatalogView:
    default_catalog: str
    default_schemas: frozenset[str]
    relations: frozenset[tuple[str, str, str]]
    catalogs: Mapping[str, str]
    temp_names: frozenset[str]
    input_names: frozenset[str] = frozenset()

    @classmethod
    def from_connection(
        cls, conn, *, extra_default_names: Iterable[str], input_names: Iterable[str] = ()
    ) -> CatalogView:
        listed = local_relations(conn)
        default_catalog = str(conn.execute("SELECT current_database()").fetchone()[0]).lower()
        databases = conn.execute("SELECT lower(database_name), type, internal FROM duckdb_databases()").fetchall()
        catalogs = {
            name: classify_catalog(name, str(engine_type).lower(), bool(internal), default_catalog)
            for name, engine_type, internal in databases
        }
        builtin = builtin_relation_names()
        relations = {(c, s, n) for (c, s, n, _kind) in listed}
        relations |= {
            (default_catalog, "main", name.lower())
            for name in extra_default_names
            if name and name.lower() not in builtin
        }
        schemas = {s for (c, s, _n, _k) in listed if c == default_catalog} | {"main"}
        temp_names = frozenset({"_agnes_local_views"})
        inputs = frozenset(name.lower() for name in input_names)
        return cls(default_catalog, frozenset(schemas), frozenset(relations), catalogs, temp_names, inputs)

    @classmethod
    def of_default_names(
        cls, names: Iterable[str], *, default_catalog: str = "analytics", input_names: Iterable[str] = ()
    ) -> CatalogView:
        relations = frozenset((default_catalog, "main", name.lower()) for name in names if name)
        return cls(
            default_catalog,
            frozenset({"main"}),
            relations,
            {default_catalog: "default"},
            frozenset({"_agnes_local_views"}),
            frozenset(name.lower() for name in input_names),
        )

    def input_collision(self) -> str | None:
        for name in sorted(self.input_names):
            if (
                (self.default_catalog, "main", name) in self.relations
                or name in self.temp_names
                or name in builtin_relation_names()
            ):
                return name
        return None


@dataclass(frozen=True)
class ResolvedRelation:
    ref: RelationRef
    catalog: str
    schema: str
    name: str
    place: Place


def _place_in(view: CatalogView, catalog: str, schema: str, name: str) -> Place:
    if catalog in REMOTE_ENGINE_ALIASES:
        return "remote"
    if catalog.startswith(_DUCKLAKE_METADATA_PREFIX):
        return "system"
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
        if name in view.input_names:
            return ResolvedRelation(ref, "temp", "main", name, "input")
        if _FILE_LIKE.search(name):
            return ResolvedRelation(ref, "", "", name, "file")
        if name in view.temp_names or name.startswith(_SYSTEM_NAME_PREFIXES):
            return ResolvedRelation(ref, "temp", "main", name, "system")
        place = _place_in(view, view.default_catalog, "main", name)
        if place == "unknown" and name in builtin_relation_names():
            place = "system"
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
