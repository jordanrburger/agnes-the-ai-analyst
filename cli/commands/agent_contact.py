from __future__ import annotations

import json
import sys
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_post, api_put
from cli.error_render import render_error

contact_app = typer.Typer(help="Choose the people an agent may ask questions.")
question_app = typer.Typer(help="Answer the questions agents ask you.")

CONSENT_TEXT = (
    "The agent will be able to ask {email} questions and will share what it already tried with them. "
    "Everything the agent writes in a question is visible to that person."
)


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


@contact_app.command("list")
def list_contacts(
    agent: str = typer.Argument(..., help="Agent slug or id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the people this agent may ask questions."""
    from cli.commands.agent import _pause_target

    resp = api_get(f"/api/v1/agents/{_pause_target(agent)}/contacts")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No contacts. Add one with: agnes agent contact add <agent> <email>")
        return
    for row in rows:
        name = f"  {row['name']}" if row.get("name") else ""
        typer.echo(f"{row['email']}{name}")


@contact_app.command("add")
def add_contact(
    agent: str = typer.Argument(..., help="Agent slug or id"),
    email: str = typer.Argument(..., help="Email of a person who can run the agent"),
    yes: bool = typer.Option(False, "--yes", help="Agree without being asked"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Let an agent you own ask a person questions.

    The person must be able to run the agent. Adding a contact records your agreement that the agent
    may share what it worked on with them. Needs an interactive (web) sign-in or your own personal
    access token.
    """
    from cli.commands.agent import _pause_target

    if not yes:
        typer.echo(CONSENT_TEXT.format(email=email.strip()))
        if not sys.stdin.isatty():
            typer.echo("Pass --yes to agree.", err=True)
            raise typer.Exit(2)
        if not typer.confirm("Allow this?"):
            raise typer.Exit(1)
    resp = api_put(f"/api/v1/agents/{_pause_target(agent)}/contacts/{_segment(email, 'email')}", json={"consent": True})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"{body['email']} is a contact of this agent." if body["created"] else f"{body['email']} already was.")


@contact_app.command("remove")
def remove_contact(
    agent: str = typer.Argument(..., help="Agent slug or id"),
    email: str = typer.Argument(..., help="Email of the contact"),
):
    """Stop letting an agent you own ask a person questions.

    Questions already open stay open.
    """
    from cli.commands.agent import _pause_target

    resp = api_delete(f"/api/v1/agents/{_pause_target(agent)}/contacts/{_segment(email, 'email')}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"{email.strip()} is no longer a contact of this agent.")


@question_app.command("answer")
def answer_question(
    question_id: str = typer.Argument(..., help="Id of the question (the target of its Inbox item)"),
    text: str = typer.Argument(..., help="Your answer"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Answer a question an agent asked you.

    The answer is shared with the agent's owner. A question that already expired keeps your answer
    for the owner without reopening its task. Needs an interactive (web) sign-in or your own
    personal access token.
    """
    resp = api_post(f"/api/v1/agent-questions/{_segment(question_id, 'question id')}/answer", json={"text": text})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    status = body["status"]
    if status == "accepted":
        typer.echo("Thank you. The agent will continue with your answer.")
    elif status == "late":
        typer.echo("The question had expired. Your answer was kept and shown to the owner; the task was not reopened.")
    else:
        typer.echo("This question was already answered, so your answer was not recorded.")
