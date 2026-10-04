"""`agnes admin ui-preview feedback <key>` — visits, votes and comments for an opt-in UI preview.

admin ui-preview feedback KEY   GET /api/admin/ui-previews/{key}/feedback
"""

from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_get
from cli.error_render import render_error

admin_ui_preview_app = typer.Typer(help="Opt-in UI previews: visits, votes and comments", no_args_is_help=True)


@admin_ui_preview_app.command("feedback")
def feedback(
    key: str = typer.Argument(..., help="Preview key, e.g. artifacts-list"),
    limit: int = typer.Option(200, "--limit", help="Max comments to show"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show visitors, returning visitors, thumbs votes and comments for one preview."""
    resp = api_get(f"/api/admin/ui-previews/{quote(key, safe='')}/feedback", params={"limit": limit})
    if resp.status_code == 501:
        typer.echo(
            "This command needs the Postgres app-state backend — this instance still runs the frozen DuckDB backend.",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code != 200:
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            body = resp.text
        typer.echo(render_error(resp.status_code, body), err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo(
        f"{key}: {data['visitors']} visitors, {data['returning']} returning, "
        f"{data['up']} thumbs up, {data['down']} thumbs down"
    )
    for c in data["comments"]:
        mark = {1: "+", -1: "-"}.get(c.get("vote"), "?")
        typer.echo(f"  [{mark}] {c.get('name') or c['user_id']} ({c.get('voted_at') or '-'}): {c['comment']}")
