from __future__ import annotations

import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_kai_app = typer.Typer(help="Admin: the Kai agent engine's settings", no_args_is_help=True)
e2b_key_app = typer.Typer(help="Manage the engine's E2B API key, kept write-only in the vault.", no_args_is_help=True)
e2b_domain_app = typer.Typer(help="Manage the engine's E2B domain, the kai.e2b_domain setting.", no_args_is_help=True)
admin_kai_app.add_typer(e2b_key_app, name="e2b-key")
admin_kai_app.add_typer(e2b_domain_app, name="e2b-domain")

_KEY_API = "/api/admin/kai/e2b-key"
_DOMAIN_API = "/api/admin/kai/e2b-domain"


def _fail(resp, context: str) -> None:
    typer.echo(f"[err] {context}: server returned {resp.status_code}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _read_e2b_key_value() -> str:
    if sys.stdin.isatty():
        return typer.prompt("E2B API key", hide_input=True)
    return sys.stdin.readline().rstrip("\n")


@e2b_key_app.command("status")
def e2b_key_status():
    """Show whether the key is set, and the configured E2B domain.

    Never shows the key — `GET /api/admin/kai/e2b-key`.

    Server-only: the key lives in the server's secrets vault and the domain in its config overlay, so there is no local copy and no --scope. Output ends with `source: server`.
    """
    resp = api_get(_KEY_API)
    if resp.status_code != 200:
        _fail(resp, "e2b-key status")
    body = resp.json()
    typer.echo("E2B key: " + ("Set" if body.get("has_value") else "Not set"))
    domain = body.get("domain") or ""
    typer.echo("E2B domain: " + (domain or "Not set (the deployment's E2B_DOMAIN applies, else e2b.dev)"))
    typer.echo("source: server")


@e2b_key_app.command("set")
def e2b_key_set():
    """Store or rotate the key from a hidden prompt or stdin, never an argument.

    Reads one line of stdin when piped. Calls `PUT /api/admin/kai/e2b-key`.
    """
    value = _read_e2b_key_value().strip()
    if not value:
        typer.echo("[err] no E2B key provided", err=True)
        raise typer.Exit(2)
    resp = api_put(_KEY_API, json={"value": value})
    if resp.status_code != 204:
        _fail(resp, "e2b-key set")
    typer.echo(
        "E2B key stored. It takes effect after `sudo /opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh apply` on the server, or at the next boot."
    )


@e2b_key_app.command("clear")
def e2b_key_clear():
    """Remove the key from the vault.

    Calls `DELETE /api/admin/kai/e2b-key`.
    """
    resp = api_delete(_KEY_API)
    if resp.status_code != 204:
        _fail(resp, "e2b-key clear")
    typer.echo("E2B key cleared")


@e2b_domain_app.command("set")
def e2b_domain_set(
    domain: str = typer.Argument("", help='e2b.dev or e2b-juliett.dev; "" clears'),
    clear: bool = typer.Option(False, "--clear", help="Clear the domain"),
):
    """Set or clear the engine's E2B domain.

    Calls `PUT /api/admin/kai/e2b-domain`.
    """
    if clear and domain:
        typer.echo("[err] pass a domain or --clear, not both", err=True)
        raise typer.Exit(2)
    resp = api_put(_DOMAIN_API, json={"domain": "" if clear else domain})
    if resp.status_code != 204:
        _fail(resp, "e2b-domain set")
    typer.echo(f"E2B domain set to {domain}" if domain else "E2B domain cleared")
