from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_post, api_put, error_detail

admin_google_chat_app = typer.Typer(
    help="Set up Google Chat notifications: the key and a test message.",
    no_args_is_help=True,
)

_API = "/api/admin/google-chat"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_google_chat_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show whether Google Chat notifications can send.

    Says whether the switch is on, whether a service account key is stored and readable (never the key),
    and the service account's email address. Server-only: the key lives in the server's vault.
    """
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"switch: {'on' if body.get('enabled') else 'off'}")
    key = "unset"
    if body.get("has_key"):
        key = "set" if body.get("usable") else "set, but cannot be read"
    typer.echo(f"service account key: {key}")
    if body.get("client_email"):
        typer.echo(f"service account: {body['client_email']}")
    typer.echo("source: server")


@admin_google_chat_app.command("set-key")
def set_key(
    file: Path = typer.Option(..., "--file", help="The service account's JSON key file", exists=True, dir_okay=False),
):
    """Store or replace the Google Chat app's service account key.

    Reads the JSON key file you downloaded from Google Cloud and stores it encrypted in the server's vault.
    The key is never shown again; the next message uses it.
    """
    value = file.read_text(encoding="utf-8")
    resp = api_put(f"{_API}/service-account-key", json={"value": value})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    typer.echo(f"Service account key stored for {body.get('client_email') or 'the service account'}.")


@admin_google_chat_app.command("unset-key")
def unset_key(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt")):
    """Remove the Google Chat service account key from the server.

    Google Chat messages stop until a new key is stored.
    """
    if not yes:
        typer.confirm("Remove the Google Chat service account key? Google Chat messages stop.", abort=True)
    resp = api_delete(f"{_API}/service-account-key")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo("Service account key removed.")


@admin_google_chat_app.command("test")
def send_test(
    rebind: bool = typer.Option(False, "--rebind", help="Forget your stored Google Chat match and look it up again"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Send yourself a Google Chat test message and see what went wrong.

    The message goes to your own Google Chat direct messages with the Agnes app. When it does not arrive,
    the answer says why and what to fix. Use --rebind after your Google Workspace account changed.
    """
    resp = api_post(f"{_API}/test", json={"rebind": rebind})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"{body.get('status')}: {body.get('reason')}")
    if body.get("detail"):
        typer.echo(body["detail"])
    if body.get("status") != "sent":
        raise typer.Exit(1)


@admin_google_chat_app.command("forget-binding")
def forget_binding(user: str = typer.Argument(..., help="The person's email address or user ID")):
    """Make Agnes look a person up in Google Chat again.

    Forgets the stored match between the person and their Google Workspace user, so the next message looks
    them up again. Use it after their Workspace user changed and their messages stopped.
    """
    from cli.commands.admin_artifacts import resolve_user_id

    user_id = resolve_user_id(user)
    resp = api_delete(f"{_API}/bindings/{quote(user_id, safe='')}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Google Chat binding forgotten for {user}; the next message looks them up again.")
