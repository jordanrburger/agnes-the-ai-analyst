from __future__ import annotations

from pathlib import Path

from cli.lib.query_scope import classify_local_failure

QUERY_DRY_RUN_CAPABILITY = "query-dry-run"

UNSUPPORTED_SERVER_MESSAGE = (
    "this server does not advertise dry-run support (an older release, or it could not be reached); "
    "nothing was sent, because a server without it would run the statement"
)

LOCAL_ESTIMATE_NOTE = "The statement runs on this machine's DuckDB, which gives no byte estimate."


def server_supports_query_dry_run() -> bool:
    from cli.lib.server_features import cached_server_features, refresh_server_features

    return QUERY_DRY_RUN_CAPABILITY in cached_server_features() or QUERY_DRY_RUN_CAPABILITY in refresh_server_features()


def explain_locally(db_path: Path, sql: str) -> None:
    from src.duckdb_conn import _open_duckdb

    conn = _open_duckdb(str(db_path), read_only=True)
    try:
        if len(conn.extract_statements(sql)) != 1:
            raise ValueError("a dry run checks exactly one statement")
        conn.execute(f"EXPLAIN {sql}")
    except Exception as exc:
        miss = classify_local_failure(exc)
        if miss is not None:
            raise miss from exc
        raise
    finally:
        conn.close()


def local_report(sql: str) -> dict:
    return {
        "dry_run": True,
        "scope": "local",
        "engine": "duckdb",
        "estimated_bytes": None,
        "estimated_bytes_note": LOCAL_ESTIMATE_NOTE,
        "rewritten_sql": sql,
    }
