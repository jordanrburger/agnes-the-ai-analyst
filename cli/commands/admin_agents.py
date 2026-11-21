from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_get, api_post
from cli.error_render import render_error

admin_agents_app = typer.Typer(help="Admin: act on any person's agent", no_args_is_help=True)


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


def _resolve_user_id(to: str) -> str:
    value = to.strip()
    if "@" not in value:
        return value
    resp = api_get("/api/users", params={"search": value, "limit": 50})
    if resp.status_code != 200:
        _fail(resp)
    matches = [u for u in resp.json() or [] if str(u.get("email") or "").lower() == value.lower()]
    if not matches:
        typer.echo(f"Error: nobody has the email {value}", err=True)
        raise typer.Exit(1)
    return str(matches[0]["id"])


@admin_agents_app.command("transfer")
def transfer(
    agent_id: str = typer.Argument(..., help="Agent id"),
    to: str = typer.Option(..., "--to", help="New owner: user id or email"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON to stdout"),
):
    """Move an agent to another active person.

    Maps to `POST /api/admin/agents/{agent_id}/transfer-ownership`. The agent
    keeps its setup, schedules and shares, and its memories and run history
    move with it; its webhooks and live agent tokens are removed and the new
    owner is told in their Inbox. The agents that sat under it stay with
    their owner and are detached from it.
    """
    new_owner = _resolve_user_id(to)
    resp = api_post(
        f"/api/admin/agents/{quote(agent_id.strip(), safe='')}/transfer-ownership",
        json={"new_owner_user_id": new_owner},
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(
        f"{body['agent_id']} now owned by {body.get('owner_name') or body['owner_id']} (address: {body['slug']})"
    )
    if body.get("revoked_tokens"):
        typer.echo(f"Revoked {body['revoked_tokens']} agent token(s) the previous owner made.")
    detached = len(body.get("detached_agents") or [])
    if detached:
        typer.echo(f"Detached {detached} agents that sat under it")
