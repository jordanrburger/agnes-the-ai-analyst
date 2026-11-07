from __future__ import annotations

import json
import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_teams_secret_app = typer.Typer(
    help="Manage the Microsoft Teams bot app password.",
    no_args_is_help=True,
)

_API = "/api/admin/teams-secrets"
_NAMES_HELP = "app_password"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_teams_secret_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show whether the Teams bot is set up, and its messaging endpoint.

    Lists whether the app password is stored (never its value), which Teams settings are filled, the app type,
    and the address to give the Azure Bot as its messaging endpoint. Server-only: the password and settings
    live on the server and are never pulled locally.
    """
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    for row in body.get("secrets", []):
        state = "set" if row.get("has_value") else "unset"
        if row.get("has_value") and not row.get("usable", True):
            state = "set, but cannot be read"
        typer.echo(f"{row['name']}: {state}")
    for row in body.get("settings", []):
        typer.echo(f"teams.{row['name']}: {'set' if row.get('source') != 'unset' else 'unset'}")
    typer.echo(f"teams.app_type: {body.get('app_type', '')}")
    typer.echo(f"messaging endpoint: {body.get('messaging_endpoint', '')}")
    typer.echo("source: server")


@admin_teams_secret_app.command("set")
def set_secret(
    name: str = typer.Argument(..., help=_NAMES_HELP),
    value_stdin: bool = typer.Option(False, "--value-stdin", help="Read the value from stdin instead of a prompt"),
):
    """Store or rotate the Teams app password (hidden prompt or stdin, never on argv)."""
    ready = api_get(_API)
    if ready.status_code != 200:
        _fail(ready)
    value = sys.stdin.readline().strip() if value_stdin else typer.prompt(name, hide_input=True)
    if not value:
        typer.echo("Error: empty value", err=True)
        raise typer.Exit(1)
    resp = api_put(f"{_API}/{name}", json={"value": value})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"{name} stored (encrypted in the server vault); the next request uses it.")


@admin_teams_secret_app.command("clear")
def clear_secret(
    name: str = typer.Argument(..., help=_NAMES_HELP),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
):
    """Clear the Teams app password from the vault."""
    if not yes:
        typer.confirm(f"Clear {name} from the vault? The Teams bot stops answering.", abort=True)
    resp = api_delete(f"{_API}/{name}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{name} cleared from the vault.")
