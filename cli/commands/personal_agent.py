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
    typer.echo(f"parked for the next digest: {body.get('pending_digest_items', 0)}")
    typer.echo(f"changes you reported as missed: {body.get('missed_reports', 0)}")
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


def _digest_lines(digest: dict) -> None:
    typer.echo(f"{digest['local_date']} {digest['id']} ({digest['state']})")
    for item in digest.get("items") or []:
        where = item.get("artifact_title") or item["artifact_id"]
        typer.echo(f"  parked: {where}: {item['summary']}")
    for event in digest.get("skipped") or []:
        flag = " [reported]" if event.get("reported") else ""
        where = event.get("artifact_title") or event["artifact_id"]
        typer.echo(f"  skipped: {event['event_id']} {event.get('kind') or ''} on {where}{flag}")
    if digest.get("unavailable_count"):
        typer.echo(f"  {digest['unavailable_count']} no longer available")


@personal_agent_app.command("digests")
def digests(
    digest_id: str | None = typer.Argument(None, metavar="[ID]", help="One digest; omit for the latest"),
    limit: int = typer.Option(7, "--limit", help="How many of the latest digests, 1 to 30"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show your agent's daily digests: what it parked and the changes it judged unimportant, with access rechecked now. Server-only: digests are server app-state, so there is no --scope."""
    resp = (
        api_get(f"/api/me/personal-agent/digests/{digest_id}")
        if digest_id
        else api_get("/api/me/personal-agent/digests", params={"limit": limit})
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    shown = [body] if digest_id else body
    if not shown:
        typer.echo("No digests yet. One arrives each day your agent has something to report.")
    for digest in shown:
        _digest_lines(digest)
    typer.echo("source: server")


@personal_agent_app.command("missed")
def missed(
    event_id: str = typer.Argument(..., metavar="EVENT_ID", help="The event_id of a skipped entry in a digest"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Tell your agent a change it judged unimportant was one you wanted to hear about. Only for changes it judged for you; see `agnes personal-agent digests`."""
    resp = api_post("/api/me/personal-agent/missed", json={"event_id": event_id})
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    state = "already reported" if body.get("already_reported") else "reported"
    typer.echo(f"{state}: {body['event_id']}")


__all__ = ["personal_agent_app"]
