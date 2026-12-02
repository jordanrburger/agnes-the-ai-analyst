from __future__ import annotations

import json
from pathlib import Path

import typer

from cli.client import api_delete, api_get, api_put
from cli.error_render import render_error

exchange_app = typer.Typer(help="Find colleagues, and decide what your agent tells other people's agents.")
rules_app = typer.Typer(help="Whether other people's agents may ask yours, and what it may share.")
exchange_app.add_typer(rules_app, name="rules")

def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/agents"), err=True)
    raise typer.Exit(1)


def _echo_json(body: object) -> None:
    typer.echo(json.dumps(body, indent=2, default=str, ensure_ascii=False))


@exchange_app.command("colleagues")
def colleagues(
    query: str = typer.Argument(..., help="Part of a name or email, as you would write it"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Find a colleague on this instance and whether their agent takes messages."""
    resp = api_get("/api/v1/colleagues", params={"q": query})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo(f"Nobody on this instance matches {query!r}.")
        return
    for row in rows:
        mark = "can be asked" if row.get("can_be_asked") else "does not accept messages from agents"
        typer.echo(f"{row['name']} <{row['email']}>  {mark}")


@rules_app.command("show")
def rules_show(as_json: bool = typer.Option(False, "--json")):
    """Show whether other people's agents may ask yours, and your Sharing Rules."""
    resp = api_get("/api/v1/me/agent-exchange-policy")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    if not body.get("answers"):
        typer.echo(
            "Other people's agents cannot ask yours. Allow it with: agnes agent exchange rules set --agent <slug> --rules ..."
        )
        return
    who = "everyone" if body["accept_from"] == "everyone" else ", ".join(body.get("allowed_emails") or []) or "nobody"
    consult = ", ".join(a.get("slug") or a["id"] for a in body.get("consult_agents") or []) or "any of your agents"
    typer.echo(f"Answering agent: {body.get('agent_name')} ({body.get('agent_slug')})")
    typer.echo(f"Who may ask: {who}")
    replies = (
        "it answers by itself, asks you when needed"
        if body.get("approval") == "when_needed"
        else "every reply waits for your ok"
    )
    typer.echo(f"Replies: {replies}")
    typer.echo(f"It may consult: {consult}")
    typer.echo(f"Sharing Rules:\n{body.get('rules') or '(none)'}")


@rules_app.command("set")
def rules_set(
    agent: str = typer.Option("", "--agent", help="Your agent that answers other people's agents (slug or id)"),
    approval: str = typer.Option(
        None,
        "--approval",
        help="when_needed (it answers by itself, asks you only when it must) or always (every reply waits for your ok)",
    ),
    rules: str = typer.Option(None, "--rules", help="What it may share and what never, in your words"),
    rules_file: Path = typer.Option(
        None, "--rules-file", exists=True, dir_okay=False, help="Read the rules from a file"
    ),
    accept_from: str = typer.Option(None, "--accept-from", help="everyone or listed"),
    allow: list[str] = typer.Option(None, "--allow", help="Who may ask, with --accept-from listed (repeatable)"),
    consult: list[str] = typer.Option(None, "--consult", help="Your agents it may consult (repeatable; none = all)"),
    clear_allow: bool = typer.Option(False, "--clear-allow", help="Empty the list of who may ask"),
    clear_consult: bool = typer.Option(False, "--clear-consult", help="Let it consult all your agents again"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Let other people's agents ask yours, or change the terms.

    --approval always makes every reply wait for your ok."""
    payload: dict = {}
    if agent.strip():
        payload["agent"] = agent.strip()
    if approval is not None:
        payload["approval"] = approval
    if rules_file is not None:
        payload["rules"] = rules_file.read_text(encoding="utf-8")
    elif rules is not None:
        payload["rules"] = rules
    if accept_from is not None:
        payload["accept_from"] = accept_from
    if allow or clear_allow:
        payload["allowed_emails"] = list(allow or [])
    if consult or clear_consult:
        payload["consult_agents"] = list(consult or [])
    resp = api_put("/api/v1/me/agent-exchange-policy", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    if as_json:
        _echo_json(resp.json())
        return
    rules_show(as_json=False)


@rules_app.command("off")
def rules_off():
    """Stop other people's agents from asking yours."""
    resp = api_delete("/api/v1/me/agent-exchange-policy")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Other people's agents can no longer ask yours.")
