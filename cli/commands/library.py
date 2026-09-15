"""`agnes library` — the unified Library view, as the web shows it.

A façade (spec §5.1, decision 5): `agnes stack`, `agnes marketplace`,
`agnes my-stack` and `agnes catalog` stay exactly as they are and remain the
specialist commands. This wraps the SAME server model through
`GET /api/library` — it never shells out to another CLI command, and it
never re-derives what the server already decided (the row set, the Access
column's `available`/`reason`, the paging).
"""

from __future__ import annotations

import json as json_lib

import typer

from cli.v2_client import V2ClientError, api_get_json

library_app = typer.Typer(
    help=(
        "Browse everything your agents can draw on (the web's Library) — "
        "see `agnes stack`, `agnes marketplace`, `agnes my-stack` and `agnes catalog` for the specialist views"
    )
)

#: Mirrors the server's own default page size (`LIBRARY_DEFAULT_PAGE_SIZE`,
#: app/library_model.py) so `--limit` unset asks for what the page shows;
#: the server clamps anything larger (`LIBRARY_MAX_PAGE_SIZE`).
DEFAULT_LIMIT = 50


def _render_typed_error(exc: V2ClientError, *, as_json: bool) -> None:
    """Print one typed CLI error and stop. Under `--json`, the top-level
    `{"error": "<code>", "message": "..."}` shape every typed CLI error uses
    (progress.md cross-plan contract); otherwise the human-readable
    renderer `V2ClientError.__str__` already provides."""
    if as_json:
        body = exc.body if isinstance(exc.body, dict) else {}
        code = body.get("error") or "request_failed"
        message = body.get("message") or str(exc)
        typer.echo(json_lib.dumps({"error": code, "message": message}))
    else:
        typer.echo(str(exc), err=True)
    raise typer.Exit(1)


@library_app.command("list")
def library_list(
    query: str = typer.Option("", "--query", help="Search the caller's Library rows server-side"),
    tab: str | None = typer.Option(None, "--tab", help="knowledge | capabilities"),
    section: str | None = typer.Option(None, "--section", help="Section key, e.g. data_package, plugin"),
    filters: list[str] = typer.Option([], "--filter", help="kind=<k> | not_added | yours | shared (repeatable)"),
    sort: str | None = typer.Option(None, "--sort", help="Sort key (the web's eight options)"),
    in_stack: bool = typer.Option(False, "--in-stack", help="Only what your agents already use"),
    limit: int = typer.Option(DEFAULT_LIMIT, "--limit", help="Rows per page"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from a previous page's next_cursor"),
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim"),
):
    """List your Library — Knowledge and Capabilities, as the web groups them."""
    params: dict = {"query": query, "filter": list(filters), "in_stack": in_stack, "limit": limit}
    if tab:
        params["tab"] = tab
    if section:
        params["section"] = section
    if sort:
        params["sort"] = sort
    if cursor:
        params["cursor"] = cursor
    try:
        body = api_get_json("/api/library", **params)
    except V2ClientError as exc:
        _render_typed_error(exc, as_json=as_json)
        return

    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return

    counts = body.get("counts", {})
    typer.echo(
        f"Knowledge: {counts.get('knowledge', 0)}   Capabilities: {counts.get('capabilities', 0)}   "
        f"Agents use it: {counts.get('in_stack', 0)}"
    )
    for tab_body in body.get("tabs", []):
        typer.echo(f"\n{tab_body['label']}")
        for sec in tab_body.get("sections", []):
            typer.echo(f"  {sec['label']} ({sec['total']})")
            for row in sec.get("rows", []):
                access = row.get("access", {})
                state = access.get("label") or (access.get("actions", {}).get("add", {}).get("label") or "")
                typer.echo(f"    {row['kind']:14s} {row['id']:28s} {row['name']:40.40s} {state}")
    if body.get("next_cursor"):
        typer.echo(f"\nMore rows: agnes library list --cursor {body['next_cursor']}", err=True)
