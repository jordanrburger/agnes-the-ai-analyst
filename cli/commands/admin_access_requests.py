from __future__ import annotations

import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_access_requests_app = typer.Typer(
    help="Data package access requests: the webhook's signing secret (write-only, vault-backed)",
    no_args_is_help=True,
)

_API = "/api/admin/access-requests/webhook-secret"


def _fail(resp, context: str) -> None:
    typer.echo(f"[err] {context}: server returned {resp.status_code}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_access_requests_app.command("webhook-secret-status")
def webhook_secret_status():
    """Show whether the access request webhook has a signing secret. Never shows it.

    Calls `GET /api/admin/access-requests/webhook-secret`. Server-only: the secret lives in the server's vault,
    so there is no local copy and no --scope. Output ends with `source: server`.
    """
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp, "webhook-secret-status")
    typer.echo("Webhook secret: " + ("Set" if resp.json().get("set") else "Not set (deliveries fail)"))
    typer.echo("source: server")


@admin_access_requests_app.command("webhook-secret-set")
def webhook_secret_set():
    """Store or rotate the signing secret from a hidden prompt or stdin, never an argument.

    At least 16 characters. Reads one line of stdin when piped. Calls `PUT /api/admin/access-requests/webhook-secret`.
    The receiver verifies the `x-agnes-signature` header of each delivery with it.
    """
    value = (
        typer.prompt("Webhook secret", hide_input=True) if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
    ).strip()
    if not value:
        typer.echo("[err] no secret provided", err=True)
        raise typer.Exit(2)
    resp = api_put(_API, json={"value": value})
    if resp.status_code != 204:
        _fail(resp, "webhook-secret-set")
    typer.echo("Webhook secret stored. The next delivery is signed with it.")


@admin_access_requests_app.command("webhook-secret-clear")
def webhook_secret_clear():
    """Remove the signing secret. Webhook deliveries fail until a new one is stored.

    Calls `DELETE /api/admin/access-requests/webhook-secret`.
    """
    resp = api_delete(_API)
    if resp.status_code != 204:
        _fail(resp, "webhook-secret-clear")
    typer.echo("Webhook secret cleared")
