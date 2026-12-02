from __future__ import annotations

import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_sensitivity_key_app = typer.Typer(
    help="The sensitivity HTTP provider's bearer token (write-only, vault-backed)", no_args_is_help=True
)

_API = "/api/admin/session-analysis/sensitivity/provider-key"


def _check(resp, context: str, ok: int) -> None:
    if resp.status_code == ok:
        return
    if resp.status_code == 404:
        typer.echo(f"[err] {context}: session sensitivity needs the session_sensitivity switch on", err=True)
        raise typer.Exit(1)
    typer.echo(f"[err] {context}: server returned {resp.status_code}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _read_token() -> str:
    if sys.stdin.isatty():
        return typer.prompt("Provider token", hide_input=True)
    return sys.stdin.readline().rstrip("\n")


@admin_sensitivity_key_app.command("status")
def sensitivity_key_status():
    """Show whether the HTTP provider's token is saved in the server's vault.

    Never shows the token — `GET /api/admin/session-analysis/sensitivity/provider-key`.

    Server-only: the token lives in the server's secrets vault, so there is no local copy and no --scope. Output ends with `source: server`.
    """
    resp = api_get(_API)
    _check(resp, "sensitivity-key status", 200)
    body = resp.json()
    typer.echo("Provider token: " + ("Set" if body.get("set") else "Not set (ratings through the HTTP provider fail)"))
    if not body.get("configured"):
        typer.echo("note: session_analysis.sensitivity.provider is not http yet")
    typer.echo("source: server")


@admin_sensitivity_key_app.command("set")
def sensitivity_key_set():
    """Store or rotate the token from a hidden prompt or stdin, never an argument.

    Reads one line of stdin when piped. Calls `PUT /api/admin/session-analysis/sensitivity/provider-key`.
    """
    value = _read_token().strip()
    if not value:
        typer.echo("[err] no provider token provided", err=True)
        raise typer.Exit(2)
    resp = api_put(_API, json={"value": value})
    _check(resp, "sensitivity-key set", 204)
    typer.echo("Provider token stored. The HTTP provider uses it on its next call.")


@admin_sensitivity_key_app.command("clear")
def sensitivity_key_clear():
    """Remove the saved provider token from the vault.

    Ratings through the HTTP provider fail until a token is set again —
    `DELETE /api/admin/session-analysis/sensitivity/provider-key`.
    """
    resp = api_delete(_API)
    _check(resp, "sensitivity-key clear", 204)
    typer.echo("Provider token cleared")
