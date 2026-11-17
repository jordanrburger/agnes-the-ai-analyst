from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_post
from cli.error_render import render_error

handoff_permission_app = typer.Typer(
    help="See, allow and take back which agents may hand work to which.\n\n"
    "Allowed pairs hand work on without asking. Unattended runs (schedules, webhooks, API and task runs) hand work only to agents allowed here; "
    "a run that tries another waits until you allow or deny it."
)


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/agents"), err=True)
    raise typer.Exit(1)


def _echo_json(body: object) -> None:
    typer.echo(json.dumps(body, indent=2, default=str, ensure_ascii=False))


def _with_owner(name: str, owner: str | None) -> str:
    return f"{name} [{owner}'s]" if owner else name


def _pair_line(pair: dict) -> str:
    allowed = f"  allowed {pair['allowed_at'][:10]}" if pair.get("allowed_at") else ""
    target = _with_owner(pair["to_agent"], pair.get("to_agent_owner"))
    return f"{pair['from_agent']} -> {target}  ({pair['from_agent_id']} -> {pair['to_agent_id']}){allowed}"


def _list(agent: str) -> dict:
    params = {"agent_id": agent.strip()} if agent.strip() else None
    resp = api_get("/api/v1/agent-handoff-permissions", params=params)
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


@handoff_permission_app.command("list")
def list_pairs(
    agent: str = typer.Option("", "--agent", help="Only pairs where this agent (id or slug) hands work on"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the pairs of agents you allowed, and handoffs waiting for you.

    Permissions are kept only in Agnes, never on your computer, so there is no --scope; output ends with
    `source: server`."""
    body = _list(agent)
    if as_json:
        _echo_json(body)
        return
    pairs = body.get("data") or []
    if not pairs:
        typer.echo("No agents are allowed to hand work to each other yet.")
    for pair in pairs:
        typer.echo(_pair_line(pair))
    for waiting in body.get("waiting") or []:
        typer.echo(
            f"Waiting for you: {waiting['handoff_id']}  {waiting['from_agent']} wants to hand off to "
            f"{_with_owner(waiting['to_agent'], waiting.get('to_agent_owner'))}: {waiting['goal'][:80]}  (agnes agent handoff allow|deny {waiting['handoff_id']})"
        )
    candidates = body.get("candidates") or []
    if candidates:
        typer.echo(
            "Could also be allowed: "
            + ", ".join(f"{_with_owner(c['name'], c.get('owner'))} ({c['id']})" for c in candidates)
        )
    typer.echo("source: server")


@handoff_permission_app.command("allow")
def allow(
    from_agent: str = typer.Argument(..., help="The agent that hands work on (id or slug)"),
    to_agent: str = typer.Argument(..., help="The agent it may hand work to (id or slug)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Allow one agent to hand work to another without asking.

    Unattended runs of the first agent then hand work to the second too. Needs a full-surface personal token (`agnes auth import-token`): the token `agnes auth login` stores
    cannot give agents new permissions."""
    resp = api_post(
        "/api/v1/agent-handoff-permissions", json={"from_agent": from_agent.strip(), "to_agent": to_agent.strip()}
    )
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    target = _with_owner(body["to_agent"], body.get("to_agent_owner"))
    typer.echo(f"Allowed: {body['from_agent']} may hand work to {target} without asking.")
    started = body.get("started") or []
    if started:
        typer.echo(f"Started {len(started)} handoff(s) that waited for you.")


def _match(value: str, pairs: list[dict], side: str) -> str:
    wanted = value.strip()
    for pair in pairs:
        if wanted == pair[f"{side}_agent_id"] or wanted.lower() == str(pair[f"{side}_agent"]).lower():
            return str(pair[f"{side}_agent_id"])
    return wanted


@handoff_permission_app.command("revoke")
def revoke(
    from_agent: str = typer.Argument(..., help="The agent that hands work on (id or name, from `list`)"),
    to_agent: str = typer.Argument(..., help="The agent it may hand work to (id or name, from `list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Take back a permission: the next handoff between the two asks you again."""
    pairs = _list("").get("data") or []
    from_id = _match(from_agent, pairs, "from")
    to_id = _match(to_agent, [p for p in pairs if p["from_agent_id"] == from_id], "to")
    resp = api_delete(f"/api/v1/agent-handoff-permissions/{quote(from_id, safe='')}/{quote(to_id, safe='')}")
    if resp.status_code != 204:
        _fail(resp)
    if as_json:
        _echo_json({"from_agent_id": from_id, "to_agent_id": to_id, "revoked": True})
        return
    typer.echo("Taken back: the next handoff between these two agents asks you again.")
