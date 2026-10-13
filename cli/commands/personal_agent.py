from __future__ import annotations

import json

import typer

from cli.client import api_get

personal_agent_app = typer.Typer(help="Your personal artifact agent: its wakes, spend and rules", no_args_is_help=True)


def _fail(resp) -> None:
    from cli.commands import artifact

    artifact._fail(resp)


def _dispositions(counts: dict) -> str:
    return ", ".join(f"{n} {name}" for name, n in sorted(counts.items())) or "no events"


@personal_agent_app.command("runs")
def runs(as_json: bool = typer.Option(False, "--json")):
    """Show whether your agent wakes, this month's spend and what its latest wakes did with your events. Server-only: wakes are server app-state, so there is no --scope."""
    resp = api_get("/api/me/personal-agent")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not body.get("provisioned"):
        typer.echo("Your personal agent starts once you have followed an artifact.")
        return
    spend = body["spend"]
    state = f"paused ({body['pause_reason']})" if body.get("pause_reason") else "waking on your events"
    typer.echo(f"agent: {state}")
    typer.echo(f"spend {spend['period']}: ${spend['settled_usd']:.4f} of ${spend['cap_usd']:.2f}")
    for batch in body.get("batches") or []:
        reason = f", {batch['defer_reason']}" if batch.get("defer_reason") else ""
        typer.echo(f"{batch['created_at']} {batch['state']}{reason}: {_dispositions(batch['dispositions'])}")
    typer.echo("source: server")


@personal_agent_app.command("rules")
def rules(as_json: bool = typer.Option(False, "--json")):
    """List your standing rules. Rules are set by asking your personal agent in a chat. Server-only: rules are server app-state, so there is no --scope."""
    resp = api_get("/api/me/personal-agent/rules")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not body:
        typer.echo("No standing rules. Ask your personal agent in a chat to set one.")
    for rule in body:
        typer.echo(f"{rule['id']} v{rule['version']}: {rule['text']}")
    typer.echo("source: server")


__all__ = ["personal_agent_app"]
