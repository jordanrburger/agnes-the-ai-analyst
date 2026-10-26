from __future__ import annotations

import json

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_jira_secret_app = typer.Typer(
    help="Admin: the Jira connector's secrets (write-only, vault-backed)", no_args_is_help=True
)

_API = "/api/admin/jira-secrets"
_NAME_HELP = "api_token or webhook_secret"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_jira_secret_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show where each Jira secret and setting resolves from, never a value.

    A value resolves from config, vault, env or is unset.
    """
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    for row in body.get("secrets", []):
        note = ""
        if not row.get("usable") and row.get("source") == "vault":
            note = "  (unreadable with the current AGNES_VAULT_KEY: treated as UNSET)"
        typer.echo(f"{row['name']}: {row['source']}{note}")
    for row in body.get("settings", []):
        typer.echo(f"jira.{row['name']}: {row['source']}")


@admin_jira_secret_app.command("set")
def set_secret(name: str = typer.Argument(..., help=_NAME_HELP)):
    """Store or rotate a Jira secret (hidden prompt, never on argv)."""
    value = typer.prompt(name, hide_input=True)
    resp = api_put(f"{_API}/{name}", json={"value": value})
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{name} stored (encrypted in the server vault); the next request uses it.")


@admin_jira_secret_app.command("clear")
def clear_secret(
    name: str = typer.Argument(..., help=_NAME_HELP),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
):
    """Clear a vault-stored Jira secret."""
    if not yes:
        typer.confirm(
            f"Clear {name} from the vault? Unless a JIRA_* environment variable still sets it, "
            "the Jira integration stops.",
            abort=True,
        )
    resp = api_delete(f"{_API}/{name}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{name} cleared from the vault.")
