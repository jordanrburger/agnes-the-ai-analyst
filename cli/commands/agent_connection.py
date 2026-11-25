from __future__ import annotations

import json
from enum import StrEnum
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put
from cli.error_render import render_error

connection_app = typer.Typer(help="Which connections an agent uses, and asking for access to one you lack.")
access_request_app = typer.Typer(help="Decide people's requests for access to a connection.")

STATE_TEXT = {
    "connected": "connected",
    "sign_in_needed": "sign in first",
    "no_access": "no access (ask an admin)",
    "requested": "access requested",
}


class Decision(StrEnum):
    approve = "approve"
    decline = "decline"


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/agents"), err=True)
    raise typer.Exit(1)


def _segment(value: str, what: str) -> str:
    cleaned = value.strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or cleaned in (".", ".."):
        typer.echo(f"Invalid {what}: {cleaned!r}.", err=True)
        raise typer.Exit(2)
    return quote(cleaned, safe="")


def _agent_id(agent: str) -> str:
    from cli.commands.agent import _resolve_agent

    return str(_resolve_agent(agent.strip())["id"])


def _echo_json(body: object) -> None:
    typer.echo(json.dumps(body, indent=2, default=str, ensure_ascii=False))


@connection_app.command("list")
def list_connections(
    agent: str = typer.Argument(..., help="Agent slug or id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List connections: whether you can use each and whether the agent does.

    Connections and their state for you are kept only in Agnes, never on your computer, so there is no
    --scope; output ends with `source: server`."""
    resp = api_get("/api/v1/chat-connections", params={"agent": _agent_id(agent)})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    rows = body.get("connections") or []
    if not rows:
        typer.echo("No connections are registered.")
    for row in rows:
        used = "used by the agent" if row["attached"] else ""
        typer.echo(f"{row['source_id']:<28} {row['name']:<28} {STATE_TEXT.get(row['state'], row['state']):<26} {used}")
    typer.echo("source: server")


@connection_app.command("attach")
def attach(
    agent: str = typer.Argument(..., help="Agent slug or id (yours)"),
    source_id: str = typer.Argument(..., help="Connection id from `agnes agent connection list`"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Let your agent use a connection you can use."""
    resp = api_put(
        f"/api/v1/chat-connections/{_segment(source_id, 'connection id')}/agent", params={"agent": _agent_id(agent)}
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    typer.echo(f"{body.get('agent_name') or agent} now uses {body['name']}.")


@connection_app.command("detach")
def detach(
    agent: str = typer.Argument(..., help="Agent slug or id (yours)"),
    source_id: str = typer.Argument(..., help="Connection id"),
):
    """Stop your agent using a connection."""
    resp = api_delete(
        f"/api/v1/chat-connections/{_segment(source_id, 'connection id')}/agent", params={"agent": _agent_id(agent)}
    )
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("The agent no longer uses that connection.")


@connection_app.command("request-access")
def request_access(
    source_id: str = typer.Argument(..., help="Connection id from `agnes agent connection list`"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Ask the admins for access to a connection you cannot use yet."""
    resp = api_post("/api/v1/connection-access-requests", json={"source_id": source_id.strip()})
    if resp.status_code not in (200, 201):
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    lead = "Asked the admins" if body.get("created") else "Already asked; still waiting"
    typer.echo(f"{lead} for access to {body['source_id']} (request {body['id']}).")


@access_request_app.command("decide")
def decide(
    request_id: str = typer.Argument(..., help="Request id from the admin Inbox"),
    decision: Decision = typer.Argument(..., help="approve or decline"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Approve or decline a person's request for access to a connection."""
    resp = api_patch(
        f"/api/admin/connection-access-requests/{_segment(request_id, 'request id')}",
        json={"decision": decision.value},
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    group = f" through group {body['group_name']}" if body.get("group_name") else ""
    typer.echo(f"Request {body['id']}: {body['status']}{group}.")
