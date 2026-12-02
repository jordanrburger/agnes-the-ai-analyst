from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_get, api_patch, api_post

BASE = "/api/admin/directory/sources"

admin_directory_source_app = typer.Typer(help="Admin: manage SCIM directory sources.")


def _fail(resp) -> None:
    try:
        body = resp.json()
        msg = body.get("detail") or body.get("error") or resp.text
    except (ValueError, AttributeError):
        msg = resp.text
    if isinstance(msg, dict):
        msg = msg.get("message") or msg.get("error") or resp.text
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


def _path(source: str, suffix: str = "") -> str:
    return f"{BASE}/{quote(source, safe='')}{suffix}"


def _show(body: dict) -> None:
    typer.echo(f"{body['name']} ({body['kind']}), source order {body['rank']}")
    typer.echo(f"  SCIM endpoint: {body['scim_endpoint']} ({body['scim_users']} users)")
    typer.echo(f"  people: {body['row_count']}, waiting under Unmatched: {body['unmatched']}")
    typer.echo(f"  last push: {body.get('last_event_at') or 'never'}")


@admin_directory_source_app.command("add")
def add(
    name: str = typer.Argument(..., help="Name of the source: lowercase letters, digits and hyphens"),
    rank: int | None = typer.Option(None, "--rank", min=1, help="Position in the source order"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Add a SCIM source."""
    body: dict = {"name": name, "kind": "scim"}
    if rank is not None:
        body["rank"] = rank
    resp = api_post(BASE, json=body)
    if resp.status_code != 201:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"Added {result['name']}.")
    _show(result)


@admin_directory_source_app.command("show")
def show(
    name: str = typer.Argument(..., help="Name of the source"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show a SCIM source: its endpoint, how many users were pushed and the last push."""
    resp = api_get(_path(name))
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _show(body)


_HELD_FIELDS = ("unit", "manager_email", "title", "name")


def _held_empty(value: str) -> list[str]:
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if parts == ["none"]:
        return []
    if not parts or "none" in parts or len(set(parts)) != len(parts) or any(p not in _HELD_FIELDS for p in parts):
        typer.echo(f"Error: --held-empty takes none or distinct names from {', '.join(_HELD_FIELDS)}.", err=True)
        raise typer.Exit(1)
    return parts


@admin_directory_source_app.command("update")
def update(
    name: str = typer.Argument(..., help="Name of the source, e.g. hr, idp-scim or sync:okta"),
    rank: int | None = typer.Option(None, "--rank", min=1, help="Position in the source order"),
    held_empty: str | None = typer.Option(
        None,
        "--held-empty",
        help="Fields the source holds when it sends them empty: unit, manager_email, title, name (comma-separated) or none",
    ),
) -> None:
    """Change a source's place in the order or the fields it holds empty."""
    body: dict = {}
    if rank is not None:
        body["rank"] = rank
    if held_empty is not None:
        body["held_empty"] = _held_empty(held_empty)
    if not body:
        typer.echo("Error: nothing to change; pass --rank or --held-empty.", err=True)
        raise typer.Exit(1)
    resp = api_patch(_path(name), json=body)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Updated {name}.")


@admin_directory_source_app.command("token")
def token(
    name: str = typer.Argument(..., help="Name of the SCIM source"),
    expires_in_days: int = typer.Option(365, "--expires-in-days", min=1, max=730),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Issue the bearer token for a SCIM source.

    It is shown once and replaces the earlier one.
    """
    resp = api_post(_path(name, "/scim-token"), json={"expires_in_days": expires_in_days})
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"SCIM endpoint: {body['scim_endpoint']}")
    typer.echo(f"Expires: {body['expires_at']}")
    typer.echo("Token (shown once):")
    typer.echo(body["token"])
