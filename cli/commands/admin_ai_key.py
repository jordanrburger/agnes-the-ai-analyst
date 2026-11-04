from __future__ import annotations

import sys
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_ai_key_app = typer.Typer(help="The AI features' key (write-only, vault-backed)", no_args_is_help=True)

_API = "/api/admin/ai/key"

_PROVIDER = typer.Option(
    None,
    "--provider",
    help="A named AI provider in ai.providers; without it, the instance's own AI key",
)


def _url(provider: str | None) -> str:
    return f"/api/admin/ai/providers/{quote(provider, safe='')}/key" if provider else _API


def _fail(resp, context: str) -> None:
    typer.echo(f"[err] {context}: server returned {resp.status_code}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _read_key() -> str:
    if sys.stdin.isatty():
        return typer.prompt("AI key", hide_input=True)
    return sys.stdin.readline().rstrip("\n")


@admin_ai_key_app.command("status")
def ai_key_status(provider: str | None = _PROVIDER):
    """Show whether an AI key is saved in the server's vault.

    Never shows the key — `GET /api/admin/ai/key`, or `GET /api/admin/ai/providers/{name}/key` with --provider.

    Server-only: the key lives in the server's secrets vault, so there is no local copy and no --scope. Output ends with `source: server`.
    """
    resp = api_get(_url(provider))
    if resp.status_code != 200:
        _fail(resp, "ai-key status")
    body = resp.json()
    if provider:
        typer.echo(
            f"AI provider {provider} key: " + ("Set" if body.get("set") else "Not set (calls routed to it fail)")
        )
        if not body.get("configured"):
            typer.echo(f"note: ai.providers has no {provider} yet")
    else:
        typer.echo("AI key: " + ("Set" if body.get("set") else "Not set (the ai.api_key in the configuration applies)"))
    typer.echo("source: server")


@admin_ai_key_app.command("set")
def ai_key_set(provider: str | None = _PROVIDER):
    """Store or rotate the key from a hidden prompt or stdin, never an argument.

    Reads one line of stdin when piped. Calls `PUT /api/admin/ai/key`, or with --provider
    `PUT /api/admin/ai/providers/{name}/key`, the key only that provider uses.
    """
    value = _read_key().strip()
    if not value:
        typer.echo("[err] no AI key provided", err=True)
        raise typer.Exit(2)
    resp = api_put(_url(provider), json={"value": value})
    if resp.status_code != 204:
        _fail(resp, "ai-key set")
    if provider:
        typer.echo(f"Key for AI provider {provider} stored. Calls routed to it use it on their next call.")
    else:
        typer.echo("AI key stored. The AI features use it on their next call.")


@admin_ai_key_app.command("clear")
def ai_key_clear(provider: str | None = _PROVIDER):
    """Remove the saved AI key from the vault.

    The ai.api_key in the configuration, if any, takes over — `DELETE /api/admin/ai/key`. With --provider,
    `DELETE /api/admin/ai/providers/{name}/key`: calls routed to that provider fail until a key is set again.
    """
    resp = api_delete(_url(provider))
    if resp.status_code != 204:
        _fail(resp, "ai-key clear")
    typer.echo(f"Key for AI provider {provider} cleared" if provider else "AI key cleared")
