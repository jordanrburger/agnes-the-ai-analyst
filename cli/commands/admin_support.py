"""`agnes admin support-secret`: the support mirror's two shared secrets.

CLI counterpart to ``/api/admin/support-secrets``. Each subcommand maps 1:1
to one HTTP endpoint:

  - ``status``      → ``GET    /api/admin/support-secrets``
  - ``set NAME``    → ``PUT    /api/admin/support-secrets/{name}``
  - ``clear NAME``  → ``DELETE /api/admin/support-secrets/{name}``

NAME is ``AGNES_SUPPORT_INTAKE_SECRET`` (this instance to the tracker) or
``AGNES_SUPPORT_PUSH_SECRET`` (the tracker to this instance). The value is
read from a hidden prompt, never from argv (visible to co-tenants). An
environment variable of the same name on the server always wins over the
vault: ``set`` for it stores the value staged, and says it is not active
until that variable is removed.
"""

from __future__ import annotations

import json

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_support_secret_app = typer.Typer(
    help="Admin: the support mirror's shared secrets (write-only, vault-backed)", no_args_is_help=True
)

_API = "/api/admin/support-secrets"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_support_secret_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Where each support secret resolves from (env / vault / unset). Never a value."""
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    for row in body.get("secrets", []):
        note = ""
        if not row.get("usable") and row.get("source") == "env":
            note = "  (too short: treated as UNSET)"
        elif not row.get("usable") and row.get("source") == "vault":
            # An undecryptable row (AGNES_VAULT_KEY changed) looks the same
            # from here as a short one; name both so the repair is findable.
            note = "  (unreadable with the current AGNES_VAULT_KEY, or too short: treated as UNSET)"
        typer.echo(f"{row['name']}: {row['source']}{note}")
    inbound = body.get("inbound") or {}
    if inbound.get("mode") == "pull":
        typer.echo(f"inbound: pull, last pulled {inbound.get('last_success_at') or 'never'}")
        if inbound.get("last_error"):
            typer.echo(f"last error: {inbound['last_error']}")


@admin_support_secret_app.command("set")
def set_secret(name: str = typer.Argument(..., help="AGNES_SUPPORT_INTAKE_SECRET or AGNES_SUPPORT_PUSH_SECRET")):
    """Store or rotate a support secret (hidden prompt, never on argv)."""
    value = typer.prompt(name, hide_input=True)
    resp = api_put(f"{_API}/{name}", json={"value": value})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    state = "active" if body.get("active") else "NOT active"
    typer.echo(f"{name} stored (encrypted in the server vault), {state}: {body.get('detail', '')}")


@admin_support_secret_app.command("clear")
def clear_secret(
    name: str = typer.Argument(..., help="AGNES_SUPPORT_INTAKE_SECRET or AGNES_SUPPORT_PUSH_SECRET"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
):
    """Clear a vault-stored support secret."""
    if not yes:
        typer.confirm(
            f"Clear {name} from the vault? Unless the environment sets it, that direction of the mirror stops.",
            abort=True,
        )
    resp = api_delete(f"{_API}/{name}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{name} cleared from the vault.")
