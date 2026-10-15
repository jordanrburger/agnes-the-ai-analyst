from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_get, api_post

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


rules_app = typer.Typer(help="Your standing rules: list them, confirm or reject what your agent proposed")
personal_agent_app.add_typer(rules_app, name="rules")


def _rule_line(rule: dict) -> str:
    if rule.get("state") == "proposed":
        verb = "remove" if rule.get("action") == "remove" else "set"
        return f"{rule['id']} PROPOSED ({verb}): {rule['text']}"
    return f"{rule['id']} v{rule['version']}: {rule['text']}"


@rules_app.callback(invoke_without_command=True)
def rules(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")):
    """List your standing rules and the changes your agent proposed that wait for you. Rules are proposed by asking your personal agent in a chat and take effect when you confirm them. Server-only: rules are server app-state, so there is no --scope."""
    if ctx.invoked_subcommand is not None:
        return
    resp = api_get("/api/me/personal-agent/rules")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not body:
        typer.echo("No standing rules. Ask your personal agent in a chat to propose one.")
    for rule in body:
        typer.echo(_rule_line(rule))
    if any(rule.get("state") == "proposed" for rule in body):
        typer.echo("Run `agnes personal-agent rules confirm ID` to apply a proposal, or `reject ID` to drop it.")
    typer.echo("source: server")


@rules_app.command("confirm")
def confirm(rule_id: str = typer.Argument(..., help="Id of the proposed rule or removal, from `rules`")):
    """Apply a rule or removal your agent proposed. Run it yourself in your own terminal: a credential that belongs to an agent session is refused."""
    resp = api_post(f"/api/me/personal-agent/rules/{quote(rule_id, safe='')}/confirmation")
    if resp.status_code != 200:
        _fail(resp)
    rule = resp.json()
    typer.echo("rule removed" if rule.get("action") == "remove" else f"rule active: {rule['text']}")


@rules_app.command("reject")
def reject(rule_id: str = typer.Argument(..., help="Id of the proposed rule or removal, from `rules`")):
    """Drop a rule or removal your agent proposed. Run it yourself in your own terminal: a credential that belongs to an agent session is refused."""
    resp = api_post(f"/api/me/personal-agent/rules/{quote(rule_id, safe='')}/rejection")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("proposal rejected")


__all__ = ["personal_agent_app"]
