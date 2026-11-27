from __future__ import annotations

import json
import re

import typer

from cli.client import api_delete, api_get, api_post, api_put

recent_app = typer.Typer(
    help="List the artifacts you recently opened in a browser or the iPhone app.",
    invoke_without_command=True,
)

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")


def _fail(resp) -> None:
    from cli.commands import artifact

    artifact._fail(resp)


def _plain(value: object) -> str:
    return " ".join(_CONTROL.sub(" ", str(value or "")).split())


def _line(item: dict) -> str:
    when = _plain(item.get("last_opened_at"))
    if item.get("accessible"):
        title = _plain(item.get("title")) or _plain(item.get("artifact_id"))
        owner = f" ({_plain(item['owner_name'])})" if item.get("owner_name") else ""
        link = _plain(item.get("reader_url") or item.get("web_url"))
        return f"{when}  {title}{owner}  {link}".rstrip()
    return f"{when}  {_plain(item.get('title_seen'))}  [no longer available to you]"


@recent_app.callback()
def recent_list(
    ctx: typer.Context,
    limit: int = typer.Option(50, "--limit", min=1, max=100, help="How many to show, 1 to 100"),
    cursor: str | None = typer.Option(None, "--cursor", help="The next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the artifacts you recently opened in a browser or the iPhone app.

    Newest first. Opens in the iPhone app count from the app version that counts them. Only you see this history; opens through the CLI or an agent do not count. Server-only: the history is per-user server app-state, never pulled locally, so there is no --scope.
    """
    if ctx.invoked_subcommand is not None:
        return
    params: dict = {"limit": limit}
    if cursor:
        params["cursor"] = cursor
    resp = api_get("/api/me/recent-artifacts", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    items = body.get("items") or []
    if not items:
        typer.echo("Nothing opened recently.")
    for item in items:
        typer.echo(_line(item))
    if body.get("next_cursor"):
        typer.echo(f"more: agnes artifact recent --cursor {body['next_cursor']}")
    typer.echo(f"kept for {body.get('effective_retention_days')} days")
    typer.echo("source: server")


@recent_app.command("remove")
def recent_remove(artifact_id: str = typer.Argument(..., metavar="ARTIFACT_ID", help="Artifact id from the list")):
    """Remove one artifact from your Recently opened history.

    Opening it again adds it back.
    """
    resp = api_post("/api/me/recent-artifacts/remove", json={"artifact_id": artifact_id})
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("removed from your Recently opened history")


@recent_app.command("clear")
def recent_clear(yes: bool = typer.Option(False, "--yes", "-y", help="Clear without asking")):
    """Clear your whole Recently opened history. It cannot be undone."""
    if not yes and not typer.confirm("Clear your whole Recently opened history?"):
        raise typer.Exit(1)
    resp = api_delete("/api/me/recent-artifacts")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("cleared your Recently opened history")


@recent_app.command("retention")
def recent_retention(
    days: int | None = typer.Option(
        None, "--days", min=1, help="Keep your history this many days (up to the server limit)"
    ),
    reset: bool = typer.Option(False, "--reset", help="Follow the server limit again"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show or change how long your Recently opened history is kept.

    A shorter time deletes older entries at once; they do not come back. Server-only: the setting is per-user server app-state, so there is no --scope.
    """
    if days is not None and reset:
        typer.echo("Error: use --days or --reset, not both", err=True)
        raise typer.Exit(2)
    if days is not None or reset:
        resp = api_put("/api/me/recent-artifacts/settings", json={"retention_days": None if reset else days})
    else:
        resp = api_get("/api/me/recent-artifacts/settings")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    mine = body.get("user_retention_days")
    typer.echo(f"kept for {body.get('effective_retention_days')} days")
    typer.echo(f"your choice: {mine} days" if mine is not None else "your choice: follow the server")
    typer.echo(f"server limit: {body.get('server_retention_days')} days")
    if body.get("note"):
        typer.echo(body["note"])
    typer.echo("source: server")
