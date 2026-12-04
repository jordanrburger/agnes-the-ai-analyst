from __future__ import annotations

import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_decision_model_key_app = typer.Typer(
    help="The decision model's bearer token (write-only, vault-backed)", no_args_is_help=True
)

_API = "/api/admin/decision-model/token"


def _check(resp, context: str, ok: int) -> None:
    if resp.status_code == ok:
        return
    typer.echo(f"[err] {context}: server returned {resp.status_code}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _read_token() -> str:
    if sys.stdin.isatty():
        return typer.prompt("Decision model token", hide_input=True)
    return sys.stdin.readline().rstrip("\n")


@admin_decision_model_key_app.command("status")
def decision_model_key_status(
    check: bool = typer.Option(False, "--check", help="Also make one test call to the decision model"),
):
    """Show whether the decision model's token is saved and its address is set.

    --check also makes one test call.

    Never shows the token — `GET /api/admin/decision-model/token`.

    Server-only: the token lives in the server's secrets vault, so there is no local copy and no --scope. Output ends with `source: server`.
    """
    resp = api_get(_API, params={"check": "true"} if check else None)
    _check(resp, "decision-model-key status", 200)
    body = resp.json()
    typer.echo("Token: " + ("Set" if body.get("set") else "Not set (decision model calls fail)"))
    if not body.get("configured"):
        typer.echo("note: decision_model.url and decision_model.model are not both set")
    result = body.get("check")
    if result is not None:
        if result.get("ok"):
            typer.echo(f"Check: answered in {result.get('ms')} ms")
        else:
            typer.echo(f"Check: failed ({result.get('error')}): {result.get('detail')}")
    typer.echo("source: server")


@admin_decision_model_key_app.command("set")
def decision_model_key_set():
    """Store or rotate the token from a hidden prompt or stdin, never an argument.

    Reads one line of stdin when piped. Calls `PUT /api/admin/decision-model/token`.
    """
    value = _read_token().strip()
    if not value:
        typer.echo("[err] no decision model token provided", err=True)
        raise typer.Exit(2)
    resp = api_put(_API, json={"value": value})
    _check(resp, "decision-model-key set", 204)
    typer.echo("Decision model token stored. It is used on the next call.")


@admin_decision_model_key_app.command("clear")
def decision_model_key_clear():
    """Remove the saved token from the vault.

    Decision model calls fail until a token is set again — `DELETE /api/admin/decision-model/token`.
    """
    resp = api_delete(_API)
    _check(resp, "decision-model-key clear", 204)
    typer.echo("Decision model token cleared")
