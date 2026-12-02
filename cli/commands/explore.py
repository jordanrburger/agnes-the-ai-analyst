"""Explore commands — agnes explore {table}."""

import json
from pathlib import Path

import typer

from cli.api_paths import encode_segment
from cli.lib.query_scope import no_local_data_note, table_miss_note
from cli.lib.terminal_text import terminal_plain, terminal_text
from cli.profile import WorkspaceProfileMismatch
from cli.query_hints import refuse_profile_mismatch
from src.sql_ident import quote_ident

_VALID_SCOPES = ("auto", "local", "server")


class _LocalDbMissing(Exception):
    """Raised by `_run_explore_local` when there's no local DuckDB file yet."""


class _LocalTableMiss(Exception):
    """Raised by `_run_explore_local` when `table` isn't in the local
    DuckDB — possibly a `query_mode='remote'` or `server_only` table, which
    by design has no local view (#607)."""

    def __init__(self, table: str, available: list[str]):
        super().__init__(f"Table '{table}' not found")
        self.table = table
        self.available = available


def explore(
    table: str = typer.Argument(..., help="Table name to explore"),
    remote: bool = typer.Option(False, "--remote", help="Fetch from server"),
    scope: str = typer.Option(
        None,
        "--scope",
        help="Where to look: auto (local first, fall back to server), local, server \\[default: auto]",
    ),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Show profile and sample data for a table."""
    if scope is not None and scope not in _VALID_SCOPES:
        typer.echo(
            f"Error: --scope must be one of {', '.join(_VALID_SCOPES)} (got {scope!r}).",
            err=True,
        )
        raise typer.Exit(1)

    # `None` means --scope was not given (defaults to auto) — same sentinel
    # convention as `agnes query` so an explicit `--scope local` isn't
    # rejected as conflicting with the (harmless) default.
    scope_explicit = scope is not None
    scope = scope or "auto"

    if remote and scope_explicit and scope == "local":
        typer.echo("Error: --remote and --scope local are mutually exclusive.", err=True)
        raise typer.Exit(1)

    effective_scope = "server" if remote else scope

    if effective_scope == "server":
        _explore_remote(table, as_json)
    elif effective_scope == "local":
        _explore_local(table, as_json)
    else:
        _explore_auto(table, as_json)


def _run_explore_local(table: str, as_json: bool):
    """Execute the local-DuckDB profile lookup for `table`.

    Raises `_LocalDbMissing` if there's no local DB yet, `_LocalTableMiss`
    if `table` doesn't resolve to a table or view. Callers decide how to
    present each case (scope=local prints today's guidance and exits;
    scope=auto falls back to the server).

    Every attempt that actually reaches DuckDB (success or table-miss)
    records one `explore.local_offline` client-reported audit event to the
    local spool (`cli.lib.audit_spool`) — this command never talks to the
    server, so without this the offline-explore surface would be invisible
    to `audit_log` (F3 — audit-full-coverage plan, Task 9).
    """
    import time

    from src.duckdb_conn import _open_duckdb

    from cli.lib.audit_spool import record_local_event
    from cli.lib.workspace_resolve import resolve_data_workspace
    from src.audit_helpers import hash_args

    local_dir = resolve_data_workspace() or Path.cwd().resolve()
    db_path = local_dir / "user" / "duckdb" / "analytics.duckdb"
    if not db_path.exists():
        raise _LocalDbMissing()

    conn = _open_duckdb(str(db_path), read_only=True)
    t0 = time.perf_counter()
    try:
        # Check table exists
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_name = ?", [table]
            ).fetchall()
        ]
        if not tables:
            # Also check views
            tables = [
                r[0]
                for r in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_name = ? AND table_type='VIEW'",
                    [table],
                ).fetchall()
            ]
        if not tables:
            available = [
                r[0]
                for r in conn.execute("SELECT table_name FROM information_schema.tables ORDER BY table_name").fetchall()
            ]
            record_local_event(
                "explore.local_offline",
                {
                    "tables": [table],
                    "sql_hash": hash_args(f"DESCRIBE {table}"),
                    "rows": 0,
                    "duration_ms": int((time.perf_counter() - t0) * 1000),
                },
            )
            raise _LocalTableMiss(table, available)

        # Row count
        count = conn.execute(f"SELECT count(*) FROM {quote_ident(table)}").fetchone()[0]

        # Column info
        columns = conn.execute(f"DESCRIBE {quote_ident(table)}").fetchall()
        col_info = [{"name": c[0], "type": c[1], "nullable": c[2]} for c in columns]

        # Sample rows
        sample = conn.execute(f"SELECT * FROM {quote_ident(table)} LIMIT 5").fetchall()
        sample_cols = [desc[0] for desc in conn.description]

        record_local_event(
            "explore.local_offline",
            {
                "tables": [table],
                "sql_hash": hash_args(f"DESCRIBE {table}"),
                "rows": count,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
            },
        )

        info = {
            "table": table,
            "row_count": count,
            "columns": col_info,
            "sample_rows": [dict(zip(sample_cols, row)) for row in sample],
        }

        if as_json:
            typer.echo(json.dumps(info, indent=2, default=str))
        else:
            typer.echo(f"Table: {terminal_plain(table)}")
            typer.echo(f"Rows: {count:,}")
            from rich.console import Console
            from rich.table import Table

            typer.echo(f"Columns ({len(col_info)}):")
            for c in col_info:
                typer.echo(f"  {terminal_plain(c['name']):30s} {terminal_plain(c['type'])}")
            typer.echo(f"\nSample ({min(5, count)} rows):")
            console = Console()
            t = Table()
            for c in sample_cols:
                t.add_column(terminal_text(c))
            for row in sample:
                t.add_row(*(terminal_text(v) for v in row))
            console.print(t)
    finally:
        conn.close()


def _explore_local(table: str, as_json: bool):
    """`--scope local` behavior: today's guidance messages on failure, no
    server-side fallback."""
    try:
        _run_explore_local(table, as_json)
    except WorkspaceProfileMismatch as exc:
        refuse_profile_mismatch(exc, f"explore --remote {table}")
    except _LocalDbMissing as err:
        typer.echo("Local DuckDB not found. Run: agnes pull", err=True)
        raise typer.Exit(1) from err
    except _LocalTableMiss as miss:
        typer.echo(f"Table '{terminal_plain(miss.table)}' not found. Available:", err=True)
        for name in miss.available:
            typer.echo(f"  {terminal_plain(name)}")
        raise typer.Exit(1) from miss


def _explore_auto(table: str, as_json: bool):
    """`--scope auto` (default): look locally first, falling back to
    server-side execution when there's no local data yet or `table` isn't
    resolvable locally (possibly `remote`/`server_only`)."""
    try:
        _run_explore_local(table, as_json)
    except WorkspaceProfileMismatch as exc:
        refuse_profile_mismatch(exc, f"explore --remote {table}")
    except _LocalDbMissing:
        typer.echo(no_local_data_note(), err=True)
        _explore_remote(table, as_json)
    except _LocalTableMiss as miss:
        typer.echo(table_miss_note(terminal_plain(miss.table)), err=True)
        _explore_remote(table, as_json)


def _explore_remote(table: str, as_json: bool):
    from cli.client import api_get, error_detail

    resp = api_get(f"/api/catalog/profile/{encode_segment(table)}")
    if resp.status_code != 200:
        typer.echo(f"Profile not found: {terminal_plain(error_detail(resp))}", err=True)
        raise typer.Exit(1)

    if as_json:
        typer.echo(json.dumps(resp.json(), indent=2))
    else:
        profile = resp.json()
        typer.echo(f"Table: {terminal_plain(table)}")
        typer.echo(json.dumps(profile, indent=2, default=str))
