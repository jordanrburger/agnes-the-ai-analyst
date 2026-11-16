from __future__ import annotations

import csv
import io
import sys
from pathlib import Path
from typing import Any

import duckdb
from mcp.server.mcpserver import MCPServer

REPO_ROOT = str(Path(__file__).resolve().parents[3])

SERVER_NAME = "data"
TOOL_NAME = "query"
MAX_ROWS = 200


def connect(path: str) -> duckdb.DuckDBPyConnection:
    if REPO_ROOT not in sys.path:
        sys.path.insert(0, REPO_ROOT)
    from src.duckdb_conn import _open_duckdb

    conn = _open_duckdb(path, read_only=True)
    conn.execute("SET enable_external_access = false")
    conn.execute("SET lock_configuration = true")
    return conn


def table_lines(conn: duckdb.DuckDBPyConnection) -> list[str]:
    rows = conn.execute(
        "SELECT table_name, string_agg(column_name || ' ' || data_type, ', ' ORDER BY ordinal_position) "
        "FROM information_schema.columns WHERE table_schema = 'main' GROUP BY table_name ORDER BY table_name"
    ).fetchall()
    return [f"{name}({columns})" for name, columns in rows]


def run_query(conn: duckdb.DuckDBPyConnection, sql: str) -> str:
    try:
        cursor = conn.execute(sql)
        if cursor.description is None:
            return "The statement returned no rows."
        rows = cursor.fetchmany(MAX_ROWS + 1)
    except duckdb.Error as exc:
        return f"error: {exc}"
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow([column[0] for column in cursor.description])
    writer.writerows(rows[:MAX_ROWS])
    text = out.getvalue()
    if len(rows) > MAX_ROWS:
        text += f"(only the first {MAX_ROWS} rows are shown; aggregate in SQL to see the rest)\n"
    return text


def build_server(path: str) -> MCPServer:
    conn = connect(path)
    description = (
        "Run one read-only SQL query (DuckDB dialect) over the company tables and get up to "
        f"{MAX_ROWS} rows back as CSV. The tables: " + "; ".join(table_lines(conn)) + "."
    )
    server = MCPServer(SERVER_NAME)

    def query(sql: str) -> str:
        return run_query(conn, sql)

    server.add_tool(query, name=TOOL_NAME, description=description)
    return server


def main(argv: list[str] | None = None) -> Any:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: sql_tool.py <database.duckdb>", file=sys.stderr)
        return 2
    build_server(args[0]).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
