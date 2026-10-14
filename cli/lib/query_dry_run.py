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


def runs_locally(sql: str, workspace: Path | None) -> bool:
    from cli.lib.query_scope import local_db_path

    db_path = local_db_path(workspace)
    if db_path is None:
        return False
    referenced = _referenced_relations(sql)
    if referenced is None:
        return False
    return not referenced or referenced <= _local_relations(db_path)


def _referenced_relations(sql: str) -> set[str] | None:
    import duckdb

    con = duckdb.connect()
    try:
        tree = json.loads(con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    except (duckdb.Error, TypeError, ValueError):
        return None
    finally:
        con.close()
    if not isinstance(tree, dict) or tree.get("error"):
        return None
    names: set[str] = set()
    ctes: set[str] = set()
    _collect_relations(tree, names, ctes)
    return names - ctes


def _collect_relations(node: object, names: set[str], ctes: set[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _collect_relations(item, names, ctes)
        return
    if not isinstance(node, dict):
        return
    if node.get("type") == "BASE_TABLE":
        parts = [node.get("catalog_name"), node.get("schema_name"), node.get("table_name")]
        names.add(".".join(str(p) for p in parts if p).lower())
    cte_map = node.get("cte_map")
    if isinstance(cte_map, dict):
        for entry in cte_map.get("map") or []:
            if isinstance(entry, dict) and entry.get("key"):
                ctes.add(str(entry["key"]).lower())
    for value in node.values():
        _collect_relations(value, names, ctes)


def _local_relations(db_path: Path) -> set[str]:
    import duckdb

    try:
        con = duckdb.connect(str(db_path), read_only=True)
    except duckdb.Error:
        return set()
    try:
        rows = con.execute("SELECT table_name FROM information_schema.tables").fetchall()
    except duckdb.Error:
        return set()
    finally:
        con.close()
    return {str(name).lower() for (name,) in rows}
