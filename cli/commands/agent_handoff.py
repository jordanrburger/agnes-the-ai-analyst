from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_get, api_post
from cli.error_render import render_error

handoff_app = typer.Typer(help="Follow, allow, refuse and stop work your agents hand to each other.")

DECISION_TEXT = {
    True: "Allowed: the handoff starts now, and later ones between these two agents start without asking.",
    False: "Refused: nothing was handed over.",
}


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


def _echo_json(body: object) -> None:
    typer.echo(json.dumps(body, indent=2, default=str, ensure_ascii=False))


def _chain_line(chain: dict) -> str:
    agents = " -> ".join(agent["name"] for agent in chain.get("agents") or [])
    stoppable = "  (stoppable)" if chain.get("stoppable") else ""
    return f"{chain['chain_id']}  {chain['status']:<22} {agents}{stoppable}"


def _echo_chain(chain: dict) -> None:
    typer.echo(_chain_line(chain))
    for step in chain.get("steps") or []:
        typer.echo(
            f"  {step['handoff_id']}  {step['status']:<22} {step['from_agent']} -> {step['to_agent']}: "
            f"{step['goal'][:80]}"
        )


@handoff_app.command("list")
def list_handoffs(
    limit: int = typer.Option(20, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List single handoffs between your agents, newest first."""
    resp = api_get("/api/v1/agent-handoffs", params={"limit": limit})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("None of your agents has handed work to another yet.")
        return
    for row in rows:
        typer.echo(f"{row['id']}  {row['status']:<22} {row['from_agent']} -> {row['to_agent']}: {row['goal'][:80]}")


@handoff_app.command("chains")
def chains(
    agent: str = typer.Option("", "--agent", help="Only chains this agent (id) took part in"),
    session: str = typer.Option("", "--session", help="Only chains started in this conversation"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List chains of work your agents passed on, with every step and where each stands."""
    params = {key: value.strip() for key, value in (("agent_id", agent), ("session_id", session)) if value.strip()}
    resp = api_get("/api/v1/agent-handoff-chains", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No chains of handed-off work yet.")
        return
    for chain in rows:
        _echo_chain(chain)


@handoff_app.command("show")
def show(
    chain_id: str = typer.Argument(..., help="Chain id from `agnes agent handoff chains`"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one chain: the agents in order, each step and where it stands."""
    resp = api_get(f"/api/v1/agent-handoff-chains/{_segment(chain_id, 'chain id')}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    _echo_chain(body)


@handoff_app.command("stop")
def stop(
    chain_id: str = typer.Argument(..., help="Chain id from `agnes agent handoff chains`"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Stop a whole chain: every agent still working or waiting in it stops."""
    resp = api_post(f"/api/v1/agent-handoff-chains/{_segment(chain_id, 'chain id')}/stop")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    _echo_chain(body)


def _decide(handoff_id: str, allow: bool, as_json: bool) -> None:
    verb = "allow" if allow else "deny"
    resp = api_post(f"/api/v1/agent-handoffs/{_segment(handoff_id, 'handoff id')}/{verb}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    if not body.get("changed"):
        typer.echo(f"Already decided: {body.get('state')}.")
        return
    typer.echo(DECISION_TEXT[allow])


@handoff_app.command("allow")
def allow(
    handoff_id: str = typer.Argument(..., help="Id of a step waiting for your permission"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Allow one agent to hand work to another; later handoffs between the two start without asking.

    Needs a full-surface personal token (`agnes auth import-token`): the token `agnes auth login` stores
    cannot give agents new permissions."""
    _decide(handoff_id, True, as_json)


@handoff_app.command("deny")
def deny(
    handoff_id: str = typer.Argument(..., help="Id of a step waiting for your permission"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Refuse a handoff waiting for your permission; nothing is handed over."""
    _decide(handoff_id, False, as_json)
