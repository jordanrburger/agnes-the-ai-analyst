from __future__ import annotations

import json
import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_voice_secret_app = typer.Typer(
    help="Admin: voice-call secrets - Gemini API key and Twilio credentials (write-only, vault-backed)",
    no_args_is_help=True,
)

_API = "/api/admin/voice-secrets"
_NAMES_HELP = "gemini_api_key, twilio_account_sid or twilio_auth_token"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_voice_secret_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Which voice-call secrets are stored in the vault. Never a value."""
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    for row in body.get("secrets", []):
        typer.echo(f"{row['name']}: {'set' if row.get('has_value') else 'unset'}")


@admin_voice_secret_app.command("set")
def set_secret(
    name: str = typer.Argument(..., help=_NAMES_HELP),
    value_stdin: bool = typer.Option(False, "--value-stdin", help="Read the value from stdin instead of a prompt"),
):
    """Store or rotate a voice-call secret (hidden prompt or stdin, never on argv)."""
    value = sys.stdin.readline().strip() if value_stdin else typer.prompt(name, hide_input=True)
    if not value:
        typer.echo("Error: empty value", err=True)
        raise typer.Exit(1)
    resp = api_put(f"{_API}/{name}", json={"value": value})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"{name} stored (encrypted in the server vault); the next call uses it.")


@admin_voice_secret_app.command("clear")
def clear_secret(
    name: str = typer.Argument(..., help=_NAMES_HELP),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
):
    """Clear a voice-call secret from the vault."""
    if not yes:
        typer.confirm(f"Clear {name} from the vault? Calls that need it stop working.", abort=True)
    resp = api_delete(f"{_API}/{name}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{name} cleared from the vault.")
