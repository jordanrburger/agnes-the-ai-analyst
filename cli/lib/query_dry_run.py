from __future__ import annotations

import json
from pathlib import Path

QUERY_DRY_RUN_CAPABILITY = "query-dry-run"

UNSUPPORTED_SERVER_MESSAGE = (
    "this server did not confirm dry-run support just now (an older release, or it could not be reached); "
    "nothing was sent, because a server without it would run the statement"
)

LOCAL_ESTIMATE_NOTE = "The statement runs on this machine's DuckDB, which gives no byte estimate."

LOCAL_UNCHECKED_NOTE = (
    "Local statements are not checked by a dry run: nothing was bound, so a table or column that does not "
    "exist locally is not reported. Dry-run with the server scope for the server's checks and the BigQuery "
    "scan estimate."
)


def server_supports_query_dry_run() -> bool:
    from cli.lib.server_features import fetch_server_features

    live = fetch_server_features()
    return live is not None and QUERY_DRY_RUN_CAPABILITY in live


def local_report(sql: str) -> dict:
    return {
        "dry_run": True,
        "scope": "local",
        "engine": "duckdb",
        "estimated_bytes": None,
        "estimated_bytes_note": LOCAL_ESTIMATE_NOTE,
        "check_note": LOCAL_UNCHECKED_NOTE,
        "rewritten_sql": sql,
    }


def local_scope(sql: str, workspace: Path | None) -> tuple[bool, str | None]:
    from cli.lib.query_scope import local_db_path

    db_path = local_db_path(workspace)
    if db_path is None:
        return False, None
    referenced = _referenced_relations(sql)
    if referenced is None:
        return False, None
    missing = sorted(referenced - _local_relations(db_path))
    return not missing, (missing[0] if missing else None)


def _referenced_relations(sql: str) -> set[str] | None:
    import duckdb

    from src.duckdb_conn import _open_duckdb

    con = _open_duckdb(":memory:")
    try:
        tree = json.loads(con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    except (duckdb.Error, TypeError, ValueError):
        return None
    finally:
        con.close()
    if not isinstance(tree, dict) or tree.get("error"):
        return None
    names: set[str] = set()
    _collect_relations(tree, frozenset(), names)
    return names


def _collect_relations(node: object, visible_ctes: frozenset[str], names: set[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _collect_relations(item, visible_ctes, names)
        return
    if not isinstance(node, dict):
        return
    if node.get("type") == "BASE_TABLE":
        catalog, schema, table = node.get("catalog_name"), node.get("schema_name"), str(node.get("table_name") or "")
        if not catalog and not schema and table.lower() in visible_ctes:
            return
        names.add(".".join(str(p) for p in (catalog, schema, table) if p).lower())
        return
    scope = visible_ctes
    cte_map = node.get("cte_map")
    if isinstance(cte_map, dict):
        for entry in cte_map.get("map") or []:
            if not isinstance(entry, dict):
                continue
            _collect_relations(entry.get("value"), scope, names)
            if entry.get("key"):
                scope = scope | {str(entry["key"]).lower()}
    recursive_name = str(node.get("cte_name") or "").lower() if node.get("type") == "RECURSIVE_CTE_NODE" else ""
    for key, value in node.items():
        if key == "cte_map":
            continue
        branch_scope = scope | {recursive_name} if recursive_name and key == "right" else scope
        _collect_relations(value, branch_scope, names)


def _local_relations(db_path: Path) -> set[str]:
    import duckdb

    from src.duckdb_conn import _open_duckdb

    try:
        con = _open_duckdb(str(db_path), read_only=True)
    except duckdb.Error:
        return set()
    try:
        rows = con.execute("SELECT table_catalog, table_schema, table_name FROM information_schema.tables").fetchall()
    except duckdb.Error:
        return set()
    finally:
        con.close()
    names: set[str] = set()
    for catalog, schema, table in rows:
        names.update({str(table).lower(), f"{schema}.{table}".lower(), f"{catalog}.{schema}.{table}".lower()})
    return names
