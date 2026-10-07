from __future__ import annotations

import json
import sys
import time
import webbrowser

import typer

from cli.client import api_delete, api_get
from cli.config import get_server_url
from cli.error_render import render_error

sources_app = typer.Typer(help="Your own accounts on data sources: status, connect, disconnect.")

_CONNECTIONS = ("bigquery",)

_POLL_INTERVAL_SECONDS = 3
_POLL_TIMEOUT_SECONDS = 180


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _check_connection(connection: str) -> None:
    if connection not in _CONNECTIONS:
        typer.echo(f"Unknown source '{connection}'. Supported: {', '.join(_CONNECTIONS)}.", err=True)
        raise typer.Exit(2)


def _status() -> list[dict]:
    resp = api_get("/api/source-credentials")
    if resp.status_code != 200:
        _fail(resp)
    return resp.json() or []


def _entry(connection: str) -> dict:
    for item in _status():
        if item.get("connection") == connection:
            return item
    return {}


@sources_app.command("status")
def sources_status(as_json: bool = typer.Option(False, "--json", help="Print the raw JSON response")):
    """Show whether your account is connected for each source, and whether it is required."""
    items = _status()
    if as_json:
        typer.echo(json.dumps(items, indent=2))
        return
    for item in items:
        connection = item.get("connection", "?")
        if item.get("connected"):
            state = f"connected as {item.get('display_key') or '?'}"
        elif item.get("status") == "expired":
            state = "expired — reconnect"
        else:
            state = "not connected"
        need = "required" if item.get("required") else "optional"
        typer.echo(f"{connection:<12} {state:<40} ({need})")
        if not item.get("connected") and item.get("required"):
            typer.echo(f"  Queries on {connection} are refused until you run: agnes sources connect {connection}")


@sources_app.command("connect")
def sources_connect(
    connection: str = typer.Argument(..., help="Source to connect your account for (bigquery)"),
    no_browser: bool = typer.Option(False, "--no-browser", help="Only print the URL"),
    timeout: int = typer.Option(_POLL_TIMEOUT_SECONDS, "--timeout", help="Seconds to wait for the browser flow"),
):
    """Connect your own account: prints the connect URL and, in a terminal, opens it and waits.

    The flow finishes in your browser, which must carry a signed-in session
    for the same account; the CLI token never reaches the browser.
    """
    _check_connection(connection)
    url = f"{get_server_url().rstrip('/')}/api/source-credentials/{connection}/connect"
    typer.echo(f"Open this URL in your browser to connect {connection}:\n  {url}")
    if no_browser or not _interactive():
        typer.echo("Then check with: agnes sources status")
        return

    before = _entry(connection)
    baseline = before.get("updated_at") if before.get("connected") else None
    webbrowser.open(url)
    typer.echo("Waiting for you to finish in the browser…")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(_POLL_INTERVAL_SECONDS)
        now = _entry(connection)
        if now.get("connected") and now.get("updated_at") != baseline:
            typer.echo(f"Connected {connection} as {now.get('display_key') or '?'}.")
            return
    typer.echo(
        "Timed out waiting for the connection. Finish in the browser, then run `agnes sources status`.",
        err=True,
    )
    raise typer.Exit(1)


@sources_app.command("disconnect")
def sources_disconnect(
    connection: str = typer.Argument(..., help="Source to disconnect your account from (bigquery)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Disconnect your account: the stored credential is deleted and revoked at the provider."""
    _check_connection(connection)
    if not yes and not typer.confirm(f"Disconnect your {connection} account?"):
        raise typer.Abort()
    resp = api_delete(f"/api/source-credentials/{connection}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Disconnected {connection}.")
