from __future__ import annotations

import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_openai_key_app = typer.Typer(help="OpenAI chat key in the server vault", no_args_is_help=True)
KEY_API = "/api/admin/chat/openai-key"


def _check(response, status: int) -> None:
    if response.status_code != status:
        typer.echo(f"Server returned {response.status_code}: {error_detail(response)}", err=True)
        raise typer.Exit(1)


@admin_openai_key_app.command("status", help="Read key presence from the server; never the key value.")
def status() -> None:
    response = api_get(KEY_API)
    _check(response, 200)
    typer.echo("OpenAI key: " + ("Set" if response.json()["has_value"] else "Not set"))
    typer.echo("source: server")


@admin_openai_key_app.command("set", help="Set the key from a hidden prompt or one line of stdin.")
def set_key() -> None:
    value = typer.prompt("OpenAI API key", hide_input=True) if sys.stdin.isatty() else sys.stdin.readline().strip()
    if not value:
        typer.echo("No key provided", err=True)
        raise typer.Exit(2)
    response = api_put(KEY_API, json={"value": value})
    _check(response, 204)
    typer.echo("OpenAI key stored. It applies to the next model call.")


@admin_openai_key_app.command("clear", help="Delete the OpenAI key from the server vault.")
def clear_key() -> None:
    response = api_delete(KEY_API)
    _check(response, 204)
    typer.echo("OpenAI key cleared")
