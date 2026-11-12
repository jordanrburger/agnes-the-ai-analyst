from __future__ import annotations

import json

import typer


def render_toolset(body: dict, *, as_json: bool, heading: str | None = None) -> None:
    check = body.get("check")
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        if check == "failed":
            raise typer.Exit(1)
        return
    if heading:
        typer.echo(heading)
    if check == "failed":
        typer.echo(f"Could not check this agent's tools: {body.get('message') or body.get('code')}", err=True)
        raise typer.Exit(1)
    if check == "not_supported":
        typer.echo(f"Not checked: {body.get('message')}")
        return
    tools = body.get("tools") or []
    sources = body.get("sources") or []
    hidden = int(body.get("hidden_unavailable") or 0)
    if not tools and not sources and not hidden:
        typer.echo("No passthrough tools apply to this agent.")
        return
    typer.echo(f"{'STATUS':<12}{'TOOL':<32} {'CONNECTION':<24} WHY")
    for tool in tools:
        typer.echo(
            f"{tool.get('status', ''):<12}{tool.get('name', ''):<32} {tool.get('source_name', ''):<24} "
            f"{tool.get('code') or ''}"
        )
        if tool.get("status") != "available":
            typer.echo(f"{'':<12}{tool.get('message') or ''}")
            if tool.get("remedy"):
                typer.echo(f"{'':<12}{tool['remedy']}")
        elif tool.get("asks_approval"):
            typer.echo(f"{'':<12}You may be asked to approve each use.")
    for source in sources:
        typer.echo(
            f"{'unavailable':<12}{'(connection)':<32} {source.get('source_name') or '':<24} {source.get('code')}"
        )
        typer.echo(f"{'':<12}{source.get('message') or ''}")
    if hidden:
        typer.echo(f"{hidden} more tool(s) are unavailable; the agent's owner can say why.")
    typer.echo(f"Checked at {body.get('checked_at')} (passthrough tools only).")
