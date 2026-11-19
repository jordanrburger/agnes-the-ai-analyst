from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from scripts.eval.checks import CheckRefused, connect
from scripts.eval.company_build import COLLECTION_PREFIX
from scripts.eval.corpus_gen import load_company
from scripts.eval.lock import Lock, load_lock, verify_lock
from scripts.eval.wide_company.cases import readable_by
from scripts.eval.wide_company.layer import lock_cases
from scripts.eval.wide_company.layer_load import _database_env

EXPORT_FILE = "merged_facts.duckdb"
EXPORT_MANIFEST = "merged_facts.json"
EXPORT_VERSION = "test-a-merged-facts-2"

SOURCE_QUERIES = {
    "facts": "SELECT id, type FROM facts ORDER BY id",
    "aliases": "SELECT fact_id, natural_key FROM node_aliases ORDER BY fact_id, natural_key",
    "edges": "SELECT id, src, type, dst FROM edges ORDER BY id",
    "alias_sources": (
        "SELECT a.fact_id, s.natural_key, k.name FROM node_alias_sources s "
        "JOIN node_aliases a ON a.type = s.type AND a.natural_key = s.natural_key "
        "JOIN file_corpora k ON k.id = s.corpus_id ORDER BY 1, 2, 3"
    ),
    "claims": (
        "SELECT c.id, c.fact_id, c.edge_id, k.name, f.filename, c.document_date::text, c.attrs::text, c.quote "
        "FROM claims c JOIN corpus_files f ON f.id = c.corpus_file_id JOIN file_corpora k ON k.id = c.corpus_id "
        "ORDER BY c.id"
    ),
}
TABLES = {
    "facts": "id VARCHAR, type VARCHAR",
    "aliases": "fact_id VARCHAR, natural_key VARCHAR",
    "edges": "id VARCHAR, src VARCHAR, type VARCHAR, dst VARCHAR",
    "alias_sources": "fact_id VARCHAR, natural_key VARCHAR, audience VARCHAR",
    "claims": (
        "id VARCHAR, fact_id VARCHAR, edge_id VARCHAR, audience VARCHAR, document VARCHAR, "
        "document_date VARCHAR, attrs VARCHAR, quote VARCHAR"
    ),
}
VISIBLE_SQL = {
    "fact_entities": """
        WITH readable AS (SELECT * FROM src.claims WHERE list_contains($readable, audience)),
        shown AS (
            SELECT fact_id AS id FROM readable WHERE fact_id IS NOT NULL
            UNION SELECT e.src FROM src.edges e JOIN readable r ON r.edge_id = e.id
            UNION SELECT e.dst FROM src.edges e JOIN readable r ON r.edge_id = e.id
        )
        SELECT f.id, f.type, string_agg(a.natural_key, '; ' ORDER BY a.natural_key) AS names
        FROM src.facts f JOIN shown s ON s.id = f.id
        LEFT JOIN (
            SELECT DISTINCT fact_id, natural_key FROM src.alias_sources WHERE list_contains($readable, audience)
        ) a ON a.fact_id = f.id
        GROUP BY f.id, f.type ORDER BY f.id
    """,
    "fact_attributes": """
        SELECT r.fact_id AS entity_id, f.type AS entity_type, k.key AS attribute,
               json_extract_string(r.attrs, '$."' || k.key || '"') AS value,
               r.document, r.document_date, r.quote
        FROM src.claims r JOIN src.facts f ON f.id = r.fact_id,
             (SELECT unnest(json_keys(r.attrs)) AS key) k
        WHERE r.fact_id IS NOT NULL AND list_contains($readable, r.audience)
        ORDER BY r.fact_id, k.key, r.document
    """,
    "fact_relations": """
        SELECT e.src AS source_id, e.type AS relation, e.dst AS target_id, r.attrs AS attributes,
               r.document, r.document_date, r.quote
        FROM src.claims r JOIN src.edges e ON e.id = r.edge_id
        WHERE list_contains($readable, r.audience)
        ORDER BY e.src, e.type, e.dst, r.document
    """,
}


def _audience(collection: str) -> str:
    prefix = f"{COLLECTION_PREFIX}: "
    if not collection.startswith(prefix):
        raise CheckRefused(f"a claim comes from the collection {collection!r}, not one of the company's documents")
    return collection[len(prefix) :]


def _source_rows(url: str) -> dict[str, list[tuple[Any, ...]]]:
    import psycopg

    with psycopg.connect(url) as pg:
        if pg.execute("SELECT count(*) FROM corrections").fetchone() != (0,):
            raise CheckRefused("the graph carries corrections, which this export doesn't apply")
        if pg.execute("SELECT count(*) FROM claims WHERE audience IS NOT NULL").fetchone() != (0,):
            raise CheckRefused("some claims carry an audience tag, which this export doesn't apply")
        rows = {name: [tuple(r) for r in pg.execute(sql).fetchall()] for name, sql in SOURCE_QUERIES.items()}
    rows["claims"] = [(r[0], r[1], r[2], _audience(str(r[3])), *r[4:]) for r in rows["claims"]]
    rows["alias_sources"] = [(r[0], r[1], _audience(str(r[2]))) for r in rows["alias_sources"]]
    return rows


def _content_sha(rows: Mapping[str, Sequence[tuple[Any, ...]]]) -> str:
    text = json.dumps({name: [list(r) for r in rows[name]] for name in sorted(rows)}, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def write_export(rows: Mapping[str, Sequence[tuple[Any, ...]]], out: Path) -> Path:
    from src.duckdb_conn import _open_duckdb

    out.mkdir(parents=True, exist_ok=True)
    path = out / EXPORT_FILE
    path.unlink(missing_ok=True)
    conn = _open_duckdb(str(path))
    try:
        for name, columns in TABLES.items():
            conn.execute(f"CREATE TABLE {name} ({columns})")
            if rows[name]:
                marks = ", ".join("?" for _ in columns.split(","))
                conn.executemany(f"INSERT INTO {name} VALUES ({marks})", [list(r) for r in rows[name]])
    finally:
        conn.close()
    return path


def visible_facts(export: Path, readable: Iterable[str]) -> dict[str, tuple[list[str], list[tuple[Any, ...]]]]:
    from src.duckdb_conn import _open_duckdb

    conn = _open_duckdb(":memory:")
    try:
        conn.execute(f"ATTACH '{export}' AS src (READ_ONLY)")
        out = {}
        for name, sql in VISIBLE_SQL.items():
            cursor = conn.execute(sql, {"readable": sorted(readable)})
            out[name] = ([d[0] for d in cursor.description], [tuple(r) for r in cursor.fetchall()])
        return out
    finally:
        conn.close()


COUNT_SQL = {
    "nodes": """
        WITH readable AS (SELECT * FROM src.claims WHERE list_contains($readable, audience)),
        shown AS (
            SELECT fact_id AS id FROM readable WHERE fact_id IS NOT NULL
            UNION SELECT e.src FROM src.edges e JOIN readable r ON r.edge_id = e.id
            UNION SELECT e.dst FROM src.edges e JOIN readable r ON r.edge_id = e.id
        )
        SELECT f.type, count(*) FROM src.facts f JOIN shown s ON s.id = f.id
        WHERE EXISTS (SELECT 1 FROM src.claims c WHERE c.fact_id = f.id)
        GROUP BY f.type
    """,
    "edges": """
        SELECT e.type, count(DISTINCT e.id) FROM src.edges e JOIN src.claims r ON r.edge_id = e.id
        WHERE list_contains($readable, r.audience) GROUP BY e.type
    """,
}


def _counts(export: Path, readable: Iterable[str]) -> tuple[dict[str, int], dict[str, int]]:
    from src.duckdb_conn import _open_duckdb

    conn = _open_duckdb(":memory:")
    try:
        conn.execute(f"ATTACH '{export}' AS src (READ_ONLY)")
        nodes, edges = (
            {str(t): int(n) for t, n in conn.execute(COUNT_SQL[kind], {"readable": sorted(readable)}).fetchall()}
            for kind in ("nodes", "edges")
        )
        return nodes, edges
    finally:
        conn.close()


def verify_export(driver: Any, lock: Lock, export: Path) -> dict[str, Any]:
    people = driver.people()
    users = {u["email"]: u for u in load_company()["users"]}
    askers = sorted({str(c["asker"]) for c in lock_cases(lock)})
    wrong = []
    for asker in askers:
        nodes, edges = _counts(export, readable_by(users[asker]))
        seen = driver.admin.request("GET", "/api/graph/type-map", token=people[asker].pat).json()
        agnes_nodes = {str(t["type"]): int(t["count"]) for t in seen.get("types") or []}
        agnes_edges = {str(t["type"]): int(t["count"]) for t in seen.get("edge_types") or []}
        if (nodes, edges) != (agnes_nodes, agnes_edges):
            wrong.append(f"{asker}: export {nodes} {edges}, Agnes {agnes_nodes} {agnes_edges}")
    if wrong:
        raise CheckRefused("the export doesn't show each asker what Agnes shows them:\n" + "\n".join(wrong[:12]))
    return {"askers_checked": len(askers)}


def export_facts(lock_path: Path, base_url: str, instance_dir: Path, out: Path) -> dict[str, Any]:
    lock = load_lock(lock_path)
    verify_lock(lock)
    (out / EXPORT_MANIFEST).unlink(missing_ok=True)
    url = _database_env(instance_dir)["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
    rows = _source_rows(url)
    path = write_export(rows, out)
    driver, _ = connect(base_url, instance_dir)
    checked = verify_export(driver, lock, path)
    manifest = {
        "version": EXPORT_VERSION,
        "lock": lock.sha256,
        "seed": int(lock.raw["seed"]),
        "content_sha256": _content_sha(rows),
        "counts": {name: len(r) for name, r in rows.items()},
        **checked,
    }
    (out / EXPORT_MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"export": str(path), **manifest}


def load_manifest(out: Path, lock: Lock) -> dict[str, Any]:
    path = out / EXPORT_MANIFEST
    if not (out / EXPORT_FILE).exists() or not path.exists():
        raise CheckRefused(f"no merged facts export at {out}; run `wide_company export-facts` first")
    manifest = dict(json.loads(path.read_text(encoding="utf-8")))
    if manifest.get("version") != EXPORT_VERSION:
        raise CheckRefused(f"{out} holds a {manifest.get('version')} export, not {EXPORT_VERSION}; export it again")
    if manifest.get("seed") != int(lock.raw["seed"]):
        raise CheckRefused(f"{out} holds the facts of world {manifest.get('seed')}, not of {lock.raw['seed']}")
    return manifest
