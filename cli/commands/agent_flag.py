from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_get
from cli.error_render import render_error

flag_app = typer.Typer(help="Read the findings and actions agents flagged for you.")


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/inbox"), err=True)
    raise typer.Exit(1)


def _line(row: dict) -> str:
    place = ", ".join(str(v) for v in (row.get("report"), row.get("line")) if v)
    parts = [row["id"], row["state"], row["kind"], row["title"]]
    if row.get("document_number"):
        parts.append(f"document {row['document_number']}")
    if place:
        parts.append(place)
    parts.append(f"by {row['agent']['name']}")
    return "  ".join(parts)


@flag_app.command("list")
def list_flags(
    agent: str = typer.Option("", "--agent", help="Only flags this agent raised (its id)"),
    report: str = typer.Option("", "--report", help="Only flags about this report, such as balance_sheet"),
    state: str = typer.Option("open", "--state", help="open, resolved or all"),
    limit: int = typer.Option(100, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the flags addressed to you, your groups or agents you own."""
    params: dict[str, str | int] = {"state": state, "limit": limit}
    if agent:
        params["agent"] = agent
    if report:
        params["report"] = report
    resp = api_get("/api/v1/agent-flags", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No flags.")
        return
    for row in rows:
        typer.echo(_line(row))


@flag_app.command("show")
def show_flag(
    flag_id: str = typer.Argument(..., help="The flag's id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one flag: what the agent found, where, and the run that raised it."""
    cleaned = flag_id.strip()
    if not cleaned or "/" in cleaned:
        typer.echo(f"Invalid flag id: {cleaned!r}.", err=True)
        raise typer.Exit(2)
    resp = api_get(f"/api/v1/agent-flags/{quote(cleaned, safe='')}")
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(_line(row))
    if row.get("body"):
        typer.echo(row["body"])
    to = row.get("to") or {}
    typer.echo(f"For: {to.get('name') or to.get('email') or to.get('id')} ({to.get('type')})")
    if row.get("link"):
        typer.echo(f"Link: {row['link']}")
    if row.get("run_url"):
        typer.echo(f"Run: {row['run_url']}")
    if row.get("resolved_at"):
        typer.echo(f"Resolved {row['resolved_at']}: {row.get('resolution') or ''}")
