from __future__ import annotations

import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_ai_key_app = typer.Typer(help="The AI features' key (write-only, vault-backed)", no_args_is_help=True)

_API = "/api/admin/ai/key"


def _fail(resp, context: str) -> None:
    typer.echo(f"[err] {context}: server returned {resp.status_code}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _read_key() -> str:
    if sys.stdin.isatty():
        return typer.prompt("AI key", hide_input=True)
    return sys.stdin.readline().rstrip("\n")


@admin_ai_key_app.command("status")
def ai_key_status():
    """Show whether an AI key is saved in the server's vault.

    Never shows the key — `GET /api/admin/ai/key`.

    Server-only: the key lives in the server's secrets vault, so there is no local copy and no --scope. Output ends with `source: server`.
    """
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp, "ai-key status")
    typer.echo(
        "AI key: " + ("Set" if resp.json().get("set") else "Not set (the ai.api_key in the configuration applies)")
    )
    typer.echo("source: server")


@admin_ai_key_app.command("set")
def ai_key_set():
    """Store or rotate the key from a hidden prompt or stdin, never an argument.

    Reads one line of stdin when piped. Calls `PUT /api/admin/ai/key`.
    """
    value = _read_key().strip()
    if not value:
        typer.echo("[err] no AI key provided", err=True)
        raise typer.Exit(2)
    resp = api_put(_API, json={"value": value})
    if resp.status_code != 204:
        _fail(resp, "ai-key set")
    typer.echo("AI key stored. The AI features use it on their next call.")


@admin_ai_key_app.command("clear")
def ai_key_clear():
    """Remove the saved AI key from the vault.

    The ai.api_key in the configuration, if any, takes over — `DELETE /api/admin/ai/key`.
    """
    resp = api_delete(_API)
    if resp.status_code != 204:
        _fail(resp, "ai-key clear")
    typer.echo("AI key cleared")
