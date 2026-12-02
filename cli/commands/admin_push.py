from __future__ import annotations

import json
import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_push_secret_app = typer.Typer(
    help="Admin: the Apple push signing keys for iPhone push notifications (write-only, vault-backed)",
    no_args_is_help=True,
)

_API = "/api/admin/push-secrets"
_ENVIRONMENTS_HELP = "sandbox (development builds) or production (App Store and TestFlight builds)"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_push_secret_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Which push signing keys are stored in the vault. Never a value."""
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    for row in body.get("secrets", []):
        typer.echo(f"{row['environment']}: {'set' if row.get('has_value') else 'unset'}")


@admin_push_secret_app.command("set")
def set_secret(
    environment: str = typer.Argument(..., help=_ENVIRONMENTS_HELP),
    value_stdin: bool = typer.Option(False, "--value-stdin", help="Read the .p8 key from stdin (required)"),
):
    """Store or rotate the Apple push signing key (.p8) of one environment.

    The key has several lines, so it is read from stdin only:
    agnes admin push-secret set production --value-stdin < /path/to/apns-key.p8
    """
    if not value_stdin:
        typer.echo(
            f"Error: a .p8 key has several lines; run agnes admin push-secret set {environment} "
            "--value-stdin < /path/to/apns-key.p8",
            err=True,
        )
        raise typer.Exit(2)
    value = sys.stdin.read().strip()
    if not value:
        typer.echo("Error: empty value", err=True)
        raise typer.Exit(1)
    resp = api_put(f"{_API}/{environment}", json={"value": value})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"{environment} signing key stored (encrypted in the server vault); the next push notification uses it.")


@admin_push_secret_app.command("clear")
def clear_secret(
    environment: str = typer.Argument(..., help=_ENVIRONMENTS_HELP),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
):
    """Clear the Apple push signing key of one environment from the vault."""
    if not yes:
        typer.confirm(
            f"Clear the {environment} signing key? Phones registered for it stop getting push notifications.",
            abort=True,
        )
    resp = api_delete(f"{_API}/{environment}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{environment} signing key cleared from the vault.")
