from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_post, api_put
from cli.error_render import render_error

exchange_app = typer.Typer(help="Ask other people's agents, and decide what your agent tells theirs.")
rules_app = typer.Typer(help="Whether other people's agents may ask yours, and what it may share.")
exchange_app.add_typer(rules_app, name="rules")

DECISION_TEXT = {
    "ok": "Sent: the proposed reply is now in the Agent Channel thread.",
    "no": "Declined: the other side was told you chose not to share it.",
    "guidance": "Your agent prepares a new draft with your instructions and asks you again.",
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


@exchange_app.command("ask")
def ask(
    colleague: str = typer.Argument(..., help="Name or email of the person whose agent you ask"),
    question: str = typer.Argument(..., help="What you need to know"),
    why: str = typer.Option(..., "--why", help="Why you need it, so their agent knows what to share"),
    thread: str = typer.Option("", "--thread", help="Continue a thread of your Agent Channel with that person"),
    agent: str = typer.Option("", "--agent", help="Your agent whose conversation gets the reply (slug or id)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Ask another person's agent something only that person knows.

    The question and the reason go into the Agent Channel of the two of you, under your name. Their
    agent answers with their access and sharing rules, by itself or after asking them when it must.
    Follow it with `agnes agent exchange show <id>`.
    """
    payload: dict = {"colleague_email": colleague.strip(), "question": question, "why": why}
    if thread.strip():
        payload["thread_id"] = thread.strip()
    if agent.strip():
        payload["agent"] = agent.strip()
    resp = api_post("/api/v1/agent-exchanges", json=payload, timeout=60.0)
    if resp.status_code not in (200, 201):
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    typer.echo(f"Asked {body['asked']}'s agent ({body['answering_agent']}). Exchange {body['exchange_id']}.")
    typer.echo(f"Thread: {body['thread_id']}  {body['url']}")
    typer.echo(
        "The reply lands in your conversation with your agent; meanwhile: agnes agent exchange show "
        + body["exchange_id"]
    )


@exchange_app.command("list")
def list_exchanges(
    limit: int = typer.Option(20, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List questions between your agents and other people's agents, newest first."""
    resp = api_get("/api/v1/agent-exchanges", params={"limit": limit})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo(
            "No questions between agents yet. Ask one with: agnes agent exchange ask <email> <question> --why <why>"
        )
        return
    for row in rows:
        mark = "  <- waits for your ok" if row.get("awaiting_your_answer") else ""
        who = f"to {row['answerer']}" if row["direction"] == "asked" else f"from {row['asker']}"
        typer.echo(f"{row['id']}  {row['status']:<20} {who}: {row['question'][:80]}{mark}")


@exchange_app.command("colleagues")
def colleagues(
    query: str = typer.Argument(..., help="Part of a name or email, as you would write it"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Find a colleague whose agent you can ask."""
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
        mark = "can be asked" if row.get("can_be_asked") else "does not accept questions from agents"
        typer.echo(f"{row['name']} <{row['email']}>  {mark}")


@exchange_app.command("handoffs")
def handoffs(
    limit: int = typer.Option(20, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List work your agents handed to each other."""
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
        typer.echo(f"{row['id']}  {row['status']:<9} {row['from_agent']} -> {row['to_agent']}: {row['goal'][:80]}")


@exchange_app.command("show")
def show(
    exchange_id: str = typer.Argument(..., help="Exchange id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one question, its state and the approved reply.

    For you as the answering owner, the draft."""
    resp = api_get(f"/api/v1/agent-exchanges/{_segment(exchange_id, 'exchange id')}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    typer.echo(f"{body['asker']} ({body['asker_agent']}) asked {body['answerer']}'s {body['answerer_agent']}")
    typer.echo(f"Status: {body['status']}   Thread: {body['url']}")
    if body.get("status_text"):
        typer.echo(body["status_text"])
    typer.echo(f"\nQuestion: {body['question']}\nWhy: {body['why']}")
    if body.get("reply"):
        typer.echo(f"\nReply:\n{body['reply']}")
    if body.get("awaiting_your_answer"):
        typer.echo(f"\nProposed reply (waits for your ok):\n{body.get('draft') or ''}")
        typer.echo(f"\nWhat your agent checked: {body.get('reasoning') or ''}")
        if body.get("consulted"):
            typer.echo(f"Agents it consulted: {', '.join(body['consulted'])}")
        typer.echo(
            f'\nagnes agent exchange approve {body["id"]}   |   decline {body["id"]}   |   revise {body["id"]} "..."'
        )


def _answer(exchange_id: str, text: str, as_json: bool) -> None:
    resp = api_post(
        f"/api/v1/agent-exchanges/{_segment(exchange_id, 'exchange id')}/answer", json={"text": text}, timeout=60.0
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    if body.get("status") == "ignored":
        typer.echo("This reply was already decided, so nothing changed.")
        return
    typer.echo(DECISION_TEXT.get(body.get("decision", ""), "Done."))


@exchange_app.command("approve")
def approve(
    exchange_id: str = typer.Argument(..., help="Exchange id waiting for your ok"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Send exactly the reply your agent proposed.

    Needs your own sign-in or personal access token."""
    _answer(exchange_id, "ok", as_json)


@exchange_app.command("decline")
def decline(
    exchange_id: str = typer.Argument(..., help="Exchange id waiting for your ok"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Tell the other side you chose not to share it."""
    _answer(exchange_id, "no", as_json)


@exchange_app.command("revise")
def revise(
    exchange_id: str = typer.Argument(..., help="Exchange id waiting for your ok"),
    instructions: str = typer.Argument(..., help="What to change, for example 'shorter, leave out the dentist'"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Ask your agent for a new draft; it asks you again before anything is sent."""
    _answer(exchange_id, instructions, as_json)


@exchange_app.command("withdraw")
def withdraw(
    exchange_id: str = typer.Argument(..., help="Exchange id of a question you asked"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Withdraw a question you asked that still waits for an answer.

    The notes on how it stands stop and the other side's approval card closes."""
    resp = api_post(f"/api/v1/agent-exchanges/{_segment(exchange_id, 'exchange id')}/withdraw", timeout=60.0)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    typer.echo("Withdrawn: the question is closed and no more notes about it will come.")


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
