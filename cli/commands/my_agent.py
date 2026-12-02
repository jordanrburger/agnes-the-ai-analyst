from __future__ import annotations

import json
import sys

import typer

from cli.client import api_get, api_post, api_put
from cli.lib.chief_of_staff import fail, my_agent
from cli.lib.chief_of_staff import import_guide as my_agent_import_guide

my_agent_app = typer.Typer(
    help="Your Default agent: the agent that works for you, and what it knows about you.", no_args_is_help=True
)

ABOUT_PATH = "/api/me/agent/about"
INSTRUCTIONS_PATH = "/api/me/agent/instructions"


def _text(value: str | None) -> str:
    content = sys.stdin.read() if value in (None, "-") else value
    return (content or "").strip()


@my_agent_app.command("show")
def show(
    instructions: bool = typer.Option(False, "--instructions", help="Also print its About section and instructions"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show your Default agent: its name and the slug other commands take."""
    body = my_agent()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"{body.get('name')} (slug: {body.get('slug') or body.get('id')})")
    if instructions:
        typer.echo("")
        typer.echo("About you:")
        typer.echo(body.get("about") or "(not written yet: agnes my-agent about -)")
        typer.echo("")
        typer.echo(body.get("instructions") or "(no instructions)")


@my_agent_app.command("about")
def about(
    text: str | None = typer.Argument(None, help="The About-you text; read from stdin when left out or given as '-'"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Replace the About-you section your Default agent reads in every conversation.

    Short Markdown about you: role and team, what you are responsible for, current
    projects, the people you work with, how you want answers and messages written.
    Never put a password, token or secret in it.
    """
    resp = api_put(ABOUT_PATH, json={"about": _text(text)})
    if resp.status_code != 200:
        fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Updated the About section of {body.get('name')} (slug: {body.get('slug')}).")


@my_agent_app.command("instruction")
def instruction(
    text: str | None = typer.Argument(None, help="The instruction; read from stdin when left out or given as '-'"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add a Standing Instruction your Default agent keeps in every conversation.

    For example "never nudge my manager".
    """
    resp = api_post(INSTRUCTIONS_PATH, json={"text": _text(text)})
    if resp.status_code != 201:
        fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Instruction kept: {body.get('text')}")


@my_agent_app.command("instructions")
def instructions_list(as_json: bool = typer.Option(False, "--json")):
    """List the Standing Instructions your Default agent keeps."""
    resp = api_get(INSTRUCTIONS_PATH)
    if resp.status_code != 200:
        fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    typer.echo(f"Standing Instructions: {len(rows)}")
    for row in rows:
        typer.echo(f"- {row.get('text')}  ({row.get('id')})")


@my_agent_app.command("import-guide")
def import_guide():
    """Print the steps for Claude Code to import what this laptop knows about you.

    Ask Claude Code: "run `agnes my-agent import-guide` and follow it".
    """
    typer.echo(my_agent_import_guide())
