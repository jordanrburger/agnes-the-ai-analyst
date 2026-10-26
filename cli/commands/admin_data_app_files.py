from __future__ import annotations

import json

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_data_app_files_secret_app = typer.Typer(
    help="Admin: object-store credentials for hosted data app files (write-only, vault-backed)",
    no_args_is_help=True,
)

_API = "/api/admin/data-app-files-secrets"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_data_app_files_secret_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show whether the bucket is configured and which credentials are stored.

    Never shows a value.
    """
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"data_apps.object_store.bucket: {'configured' if body.get('bucket_configured') else 'not configured'}")
    for row in body.get("secrets", []):
        typer.echo(f"{row['name']}: {'stored' if row.get('has_value') else 'unset'}")


@admin_data_app_files_secret_app.command("set")
def set_secret(name: str = typer.Argument(..., help="access_key or secret_key")):
    """Store or rotate a credential (hidden prompt, never on argv)."""
    value = typer.prompt(name, hide_input=True)
    resp = api_put(f"{_API}/{name}", json={"value": value})
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{name} stored (encrypted in the server vault); the next file request uses it.")


@admin_data_app_files_secret_app.command("clear")
def clear_secret(
    name: str = typer.Argument(..., help="access_key or secret_key"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
):
    """Clear a stored credential."""
    if not yes:
        typer.confirm(
            f"Clear {name} from the vault? Without the pair the server falls back to its ambient credentials.",
            abort=True,
        )
    resp = api_delete(f"{_API}/{name}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{name} cleared from the vault.")
