from __future__ import annotations

import json
from typing import Any

import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put
from cli.error_render import render_error

instructions_app = typer.Typer(help="Show and manage your standing instructions for an agent.")


def _fail(resp, slug: str) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/agents"), err=True)
    detail = body.get("detail") if isinstance(body, dict) else None
    code = detail.get("code") if isinstance(detail, dict) else None
    if code in ("instruction_not_found", "revision_not_found"):
        typer.echo(f"List yours with: agnes agent instructions list {slug}", err=True)
    elif code == "agent_not_found":
        typer.echo("List your agents with: agnes agent list", err=True)
    raise typer.Exit(1)


def _path(slug: str, tail: str = "") -> str:
    return f"/api/v1/agents/{slug}/standing-instructions{tail}"


def _print_item(number: int, row: dict[str, Any]) -> None:
    mark = ""
    if row.get("shared"):
        mark = "  [shared, older wording]" if row.get("shared_outdated") else "  [shared]"
    typer.echo(f"{number}. {row['text']}{mark}")
    typer.echo(f"   id: {row['id']}  source: {row.get('source')}  updated: {row.get('updated_at')}")


@instructions_app.command("list")
def instructions_list(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List your standing instructions for an agent and the shared ones.

    List your standing instructions for an agent, and the ones its owner shares with everyone.
    """
    resp = api_get(_path(slug))
    if resp.status_code != 200:
        _fail(resp, slug)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    limits = body.get("limits") or {}
    typer.echo(
        f"Standing instructions: {limits.get('count', 0)} of {limits.get('max_count')}, "
        f"{limits.get('chars', 0)} of {limits.get('max_chars')} characters"
    )
    if not body["data"]:
        typer.echo(
            "None yet. Tell the agent in a chat, type /remember <text>, or add one: agnes agent instructions add"
        )
    for number, row in enumerate(body["data"], start=1):
        _print_item(number, row)
    shared = body.get("shared_with_you") or []
    if shared:
        typer.echo("Shared by the agent's owner:")
        for row in shared:
            typer.echo(f"- {row['text']}")


@instructions_app.command("add")
def instructions_add(
    slug: str = typer.Argument(..., help="Agent slug"),
    text: str = typer.Argument(..., help="The instruction, in your own words"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add a standing instruction for an agent."""
    resp = api_post(_path(slug), json={"text": text})
    if resp.status_code != 201:
        _fail(resp, slug)
    row = resp.json()
    typer.echo(json.dumps(row, indent=2) if as_json else f"Remembered: {row['text']}\nid: {row['id']}")


@instructions_app.command("edit")
def instructions_edit(
    slug: str = typer.Argument(..., help="Agent slug"),
    instruction_id: str = typer.Argument(..., help="Instruction id (from `agnes agent instructions list`)"),
    text: str = typer.Argument(..., help="The new wording"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change the wording of one of your standing instructions."""
    resp = api_patch(_path(slug, f"/{instruction_id}"), json={"text": text})
    if resp.status_code != 200:
        _fail(resp, slug)
    row = resp.json()
    typer.echo(json.dumps(row, indent=2) if as_json else f"Updated: {row['text']}")


@instructions_app.command("remove")
def instructions_remove(
    slug: str = typer.Argument(..., help="Agent slug"),
    instruction_id: str = typer.Argument(..., help="Instruction id (from `agnes agent instructions list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Remove one of your standing instructions."""
    resp = api_delete(_path(slug, f"/{instruction_id}"))
    if resp.status_code != 200:
        _fail(resp, slug)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Removed: {body['text']}")
    typer.echo(f"Undo with: agnes agent instructions undo {slug} {body['revision_id']}")


@instructions_app.command("undo")
def instructions_undo(
    slug: str = typer.Argument(..., help="Agent slug"),
    revision_id: str = typer.Argument(..., help="Revision id the last change reported"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Undo the latest change to one of your standing instructions.

    Undo the latest change to one of your standing instructions, unless a later change exists.
    """
    resp = api_post(f"/api/v1/agents/{slug}/standing-instruction-revisions/{revision_id}/undo")
    if resp.status_code != 200:
        _fail(resp, slug)
    body = resp.json()
    typer.echo(json.dumps(body, indent=2) if as_json else f"Undone. The instruction is now {body['status']}.")


@instructions_app.command("share")
def instructions_share(
    slug: str = typer.Argument(..., help="Agent slug"),
    instruction_id: str = typer.Argument(..., help="Your instruction id"),
):
    """Share one of your instructions with everyone who uses the agent.

    Share one of your instructions with everyone who uses the agent (the agent's owner only).
    """
    resp = api_put(_path(slug, f"/{instruction_id}/sharing"))
    if resp.status_code != 200:
        _fail(resp, slug)
    typer.echo(f"Shared: {resp.json()['text']}")


@instructions_app.command("unshare")
def instructions_unshare(
    slug: str = typer.Argument(..., help="Agent slug"),
    instruction_id: str = typer.Argument(..., help="Your instruction id"),
):
    """Stop sharing one of your instructions (the agent's owner only)."""
    resp = api_delete(_path(slug, f"/{instruction_id}/sharing"))
    if resp.status_code != 204:
        _fail(resp, slug)
    typer.echo("No longer shared.")
