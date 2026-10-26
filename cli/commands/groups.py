from __future__ import annotations

import json

import typer

from cli.client import api_get
from cli.error_render import render_error

groups_app = typer.Typer(help="The groups you can share with.", no_args_is_help=True)


@groups_app.command("list")
def list_groups(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """List the groups you can share with, with their ids.

    Your own groups plus Everyone. An admin sees every group.
    """
    resp = api_get("/api/sharing/groups")
    if resp.status_code != 200:
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            body = resp.text
        typer.echo(render_error(resp.status_code, body), err=True)
        raise typer.Exit(1)
    groups = resp.json()
    if as_json:
        typer.echo(json.dumps(groups, indent=2))
        return
    if not groups:
        typer.echo("You can share with no group.")
        return
    width = max(len(group["name"]) for group in groups)
    for group in groups:
        typer.echo(f"{group['name']:<{width}}  {group['id']}")
