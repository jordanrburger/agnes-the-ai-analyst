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
    help="A named provider in ai.providers; without it, the instance's own AI key",
)


def _url(provider: str | None) -> str:
    if provider is None:
        return _API
    if not provider.strip():
        typer.echo("[err] --provider needs a named provider's name", err=True)
        raise typer.Exit(2)
    return f"/api/admin/ai/providers/{quote(provider.strip(), safe='')}/key"


def _check(resp, context: str, provider: str | None, ok: int) -> None:
    if resp.status_code == ok:
        return
    if provider is not None and resp.status_code == 404:
        typer.echo(f"[err] {context}: named providers need the llm_model_routing switch on", err=True)
        raise typer.Exit(1)
    _fail(resp, context)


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

    Never shows the key — `GET /api/admin/ai/key`. With --provider, the key of that named provider.

    Server-only: the key lives in the server's secrets vault, so there is no local copy and no --scope. Output ends with `source: server`.
    """
    resp = api_get(_url(provider))
    _check(resp, "ai-key status", provider, 200)
    body = resp.json()
    if provider is not None:
        typer.echo(
            f"Named provider {provider} key: " + ("Set" if body.get("set") else "Not set (calls routed to it fail)")
        )
        if not body.get("configured"):
            typer.echo(f"note: ai.providers has no {provider} yet")
    else:
        typer.echo("AI key: " + ("Set" if body.get("set") else "Not set (the ai.api_key in the configuration applies)"))
    typer.echo("source: server")


@admin_ai_key_app.command("set")
def ai_key_set(provider: str | None = _PROVIDER):
    """Store or rotate the key from a hidden prompt or stdin, never an argument.

    Reads one line of stdin when piped. Calls `PUT /api/admin/ai/key`. With --provider, it stores the key
    only that named provider uses.
    """
    url = _url(provider)
    value = _read_key().strip()
    if not value:
        typer.echo("[err] no AI key provided", err=True)
        raise typer.Exit(2)
    resp = api_put(url, json={"value": value})
    _check(resp, "ai-key set", provider, 204)
    if provider is not None:
        typer.echo(f"Key for named provider {provider} stored. Calls routed to it use it on their next call.")
    else:
        typer.echo("AI key stored. The AI features use it on their next call.")


@admin_ai_key_app.command("clear")
def ai_key_clear(provider: str | None = _PROVIDER):
    """Remove the saved AI key from the vault.

    The ai.api_key in the configuration, if any, takes over — `DELETE /api/admin/ai/key`. With --provider, the
    key of that named provider: calls routed to it fail until a key is set again.
    """
    resp = api_delete(_url(provider))
    _check(resp, "ai-key clear", provider, 204)
    typer.echo(f"Key for named provider {provider} cleared" if provider is not None else "AI key cleared")
