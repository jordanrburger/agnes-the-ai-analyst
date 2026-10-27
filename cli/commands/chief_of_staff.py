from __future__ import annotations

import json
import sys

import typer

from cli.client import api_get, api_post, api_put
from cli.lib.chief_of_staff import chief_of_staff, fail
from cli.lib.chief_of_staff import import_guide as chief_of_staff_import_guide

cos_app = typer.Typer(help="Your Chief of Staff: your personal agent, and what it knows about you.")

MEMORIES_PATH = "/api/v1/me/chief-of-staff/memories"
RULES_PATH = "/api/v1/me/chief-of-staff/rules"


def _text(value: str | None) -> str:
    content = sys.stdin.read() if value in (None, "-") else value
    return (content or "").strip()


@cos_app.command("show")
def show(
    instructions: bool = typer.Option(False, "--instructions", help="Also print its About section and instructions"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show your Chief of Staff: its name and the slug other commands take."""
    body = chief_of_staff()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"{body.get('name')} (slug: {body.get('slug') or body.get('id')})")
    if instructions:
        typer.echo("")
        typer.echo("About you:")
        typer.echo(body.get("about") or "(not written yet: agnes cos about -)")
        typer.echo("")
        typer.echo(body.get("instructions") or "(no instructions)")


@cos_app.command("about")
def about(
    text: str | None = typer.Argument(None, help="The About-you text; read from stdin when left out or given as '-'"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Replace the About-you section your Chief of Staff reads in every conversation.

    Short Markdown about you: role and team, what you are responsible for, current
    projects, the people you work with, how you want answers and messages written.
    Never put a password, token or secret in it.
    """
    resp = api_put("/api/v1/me/chief-of-staff/about", json={"about": _text(text)})
    if resp.status_code != 200:
        fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Updated the About section of {body.get('name')} (slug: {body.get('slug')}).")


@cos_app.command("remember")
def remember(
    text: str | None = typer.Argument(None, help="The note; read from stdin when left out or given as '-'"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add one note to your Chief of Staff's memory. It is active at once.

    One fact per note, in plain words: "I lead the data platform team.",
    "Ping me on Slack, not mail, for anything urgent.". Never put a password,
    token or secret in a note.
    """
    resp = api_post(MEMORIES_PATH, json={"content": _text(text)})
    if resp.status_code != 201:
        fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Remembered: {body.get('id')}")


@cos_app.command("memories")
def memories(
    status: str | None = typer.Option(None, "--status", help="active|pending|archived (default: all)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List what your Chief of Staff remembers about you."""
    resp = api_get(MEMORIES_PATH, params={"status": status} if status else {})
    if resp.status_code != 200:
        fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    typer.echo(f"Memories: {len(rows)}")
    for row in rows:
        typer.echo(f"- [{row.get('status')}] {row.get('content')}  ({row.get('id')})")


@cos_app.command("rule")
def rule(
    text: str | None = typer.Argument(None, help="The rule; read from stdin when left out or given as '-'"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add a standing rule your Chief of Staff keeps in every conversation, such as "never nudge my manager"."""
    resp = api_post(RULES_PATH, json={"text": _text(text)})
    if resp.status_code != 201:
        fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Rule kept: {body.get('text')}")


@cos_app.command("rules")
def rules(as_json: bool = typer.Option(False, "--json")):
    """List the standing rules your Chief of Staff keeps."""
    resp = api_get(RULES_PATH)
    if resp.status_code != 200:
        fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    typer.echo(f"Rules: {len(rows)}")
    for row in rows:
        typer.echo(f"- {row.get('text')}  ({row.get('id')})")


@cos_app.command("import-guide")
def import_guide():
    """Print the guide Claude Code follows to give your Chief of Staff what your laptop knows about you.

    Ask Claude Code: "run `agnes cos import-guide` and follow it".
    """
    typer.echo(chief_of_staff_import_guide())
