from __future__ import annotations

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
