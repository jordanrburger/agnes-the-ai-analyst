from __future__ import annotations

import json
from typing import Any

import typer

from cli.client import api_get, api_post
from cli.error_render import render_error

revisions_app = typer.Typer(help="Show and restore earlier versions of an agent's instructions.")

_SOURCES = {
    "manual": "edited",
    "proposal": "suggested change",
    "rollback": "restored",
    "import": "imported",
}


def _agent_id(slug: str) -> str:
    from cli.commands.agent import _resolve_agent

    return str(_resolve_agent(slug)["id"])


def _fail(resp, slug: str) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/agents"), err=True)
    detail = body.get("detail") if isinstance(body, dict) else None
    code = detail.get("code") if isinstance(detail, dict) else None
    if code == "revision_not_found":
        typer.echo(f"List them with: agnes agent revisions list {slug}", err=True)
    raise typer.Exit(1)


def _path(agent_id: str, tail: str = "") -> str:
    return f"/api/v1/agents/{agent_id}/instruction-revisions{tail}"


def _line(row: dict[str, Any]) -> str:
    who = row.get("created_by_name") or ("Agnes" if not row.get("created_by") else row["created_by"])
    mark = "  [current]" if row.get("current") else ""
    chars = f"{row.get('chars', 0)} characters"
    return f"{row['id']}  {row['created_at']}  {_SOURCES.get(row['source'], row['source'])} by {who}, {chars}{mark}"


@revisions_app.command("list")
def revisions_list(
    slug: str = typer.Argument(..., help="Agent slug"),
    limit: int = typer.Option(50, "--limit", help="How many revisions to show"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List earlier versions of an agent's instructions, newest first.

    The agent's owner and admins only. The history lives on the server, so
    there is no --scope.
    """
    agent_id = _agent_id(slug)
    resp = api_get(_path(agent_id), params={"limit": limit})
    if resp.status_code != 200:
        _fail(resp, slug)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if body.get("instructions_follow") in ("artifact", "git"):
        typer.echo(
            "This agent follows instructions from "
            + ("an artifact" if body["instructions_follow"] == "artifact" else "a template-repo file")
            + "; these revisions are the stored text it falls back to."
        )
    if not body["data"]:
        typer.echo("No revisions yet: the agent has no instructions of its own.")
    for row in body["data"]:
        typer.echo(_line(row))
        preview = (row.get("preview") or "").splitlines()
        typer.echo(f"    {preview[0] if preview else '(empty)'}")
    if body.get("has_more"):
        typer.echo(f"More revisions exist; raise --limit above {limit} to see them.")
    typer.echo("source: server")


@revisions_app.command("show")
def revisions_show(
    slug: str = typer.Argument(..., help="Agent slug"),
    revision_id: str = typer.Argument(..., help="Revision id (from `agnes agent revisions list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the full text of one version of an agent's instructions.

    The agent's owner and admins only. The history lives on the server, so
    there is no --scope.
    """
    resp = api_get(_path(_agent_id(slug), f"/{revision_id}"))
    if resp.status_code != 200:
        _fail(resp, slug)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2))
        return
    typer.echo(_line(row))
    typer.echo("")
    typer.echo(row["text"])


@revisions_app.command("restore")
def revisions_restore(
    slug: str = typer.Argument(..., help="Agent slug"),
    revision_id: str = typer.Argument(..., help="Revision id (from `agnes agent revisions list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Make an earlier version of an agent's instructions current again.

    The agent's owner only. The restore is saved as a new revision, so it can
    itself be undone; it applies from the next conversation the agent starts.
    """
    resp = api_post(_path(_agent_id(slug), f"/{revision_id}/restore"))
    if resp.status_code != 200:
        _fail(resp, slug)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2))
        return
    typer.echo(f"Restored. New revision: {row['id']}")
