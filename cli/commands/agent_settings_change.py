from __future__ import annotations

import json
import shlex
from enum import StrEnum
from urllib.parse import quote

import typer

from cli.client import api_get, api_post
from cli.error_render import render_error

settings_change_app = typer.Typer(
    help="Review, confirm, decline, undo or withdraw settings changes your agents made from chat."
)

BASE = "/api/v1/agent-settings-changes"


class StatusChoice(StrEnum):
    pending = "pending"
    applied = "applied"
    declined = "declined"
    undone = "undone"
    expired = "expired"
    failed = "failed"
    withdrawn = "withdrawn"


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/agents"), err=True)
    raise typer.Exit(1)


def _segment(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or cleaned in (".", ".."):
        typer.echo(f"Invalid change id: {cleaned!r}.", err=True)
        raise typer.Exit(2)
    return quote(cleaned, safe="")


def _echo_json(body: object) -> None:
    typer.echo(json.dumps(body, indent=2, default=str, ensure_ascii=False))


def _change_lines(change: dict) -> list[str]:
    head = f"{change['id']}  {change['status']:<9} {change.get('agent_name') or change['agent_id']}"
    return [head, *(f"    {item['label']}: {_change_text(item)}" for item in change.get("changes") or [])]


def _change_text(item: dict) -> str:
    if item.get("added") or item.get("removed"):
        added = [f"+{name}" for name in item.get("added") or []]
        removed = [f"-{name}" for name in item.get("removed") or []]
        return ", ".join([*added, *removed])
    before = "—" if item.get("before") in (None, "") else item["before"]
    return f"{before} -> {item.get('after')}"


def _echo_change(change: dict, as_json: bool) -> None:
    if as_json:
        _echo_json(change)
        return
    typer.echo("\n".join(_change_lines(change)))
    for item in change.get("revealed") or []:
        extra = " ".join(str(item[key]) for key in ("url", "secret") if item.get(key))
        typer.echo(f"    {item['label']} {extra}".rstrip())


@settings_change_app.command("list")
def list_changes(
    agent: str = typer.Option("", "--agent", help="Only changes to this agent (slug or id)"),
    status: StatusChoice | None = typer.Option(None, "--status", help="Only changes in this state"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    cursor: str = typer.Option("", "--cursor", help="Continue from a previous page's next cursor"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List settings changes your agents made or proposed from chat, newest first.

    Settings changes are kept only in Agnes, never on your computer, so there is no --scope; output ends
    with `source: server`."""
    params: dict = {"limit": limit}
    if agent.strip():
        from cli.commands.agent import _is_uuid, _resolve_agent

        params["agent_id"] = agent.strip() if _is_uuid(agent.strip()) else _resolve_agent(agent.strip())["id"]
    if status is not None:
        params["status"] = status.value
    if cursor.strip():
        params["cursor"] = cursor.strip()
    resp = api_get(BASE, params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No settings changes from chat.")
    for change in rows:
        typer.echo("\n".join(_change_lines(change)))
    if body.get("next_cursor"):
        typer.echo("More: " + _next_page_command(agent, status, limit, body["next_cursor"]))
    typer.echo("source: server")


@settings_change_app.command("show")
def show(change_id: str = typer.Argument(..., help="Change id"), as_json: bool = typer.Option(False, "--json")):
    """Show one settings change: what changed, before and after, and where it stands.

    Settings changes are kept only in Agnes, never on your computer, so there is no --scope; output ends
    with `source: server`."""
    resp = api_get(f"{BASE}/{_segment(change_id)}")
    if resp.status_code != 200:
        _fail(resp)
    _echo_change(resp.json(), as_json)
    _show_source(as_json)


def _next_page_command(agent: str, status: StatusChoice | None, limit: int, cursor: str) -> str:
    parts = ["agnes agent settings-change list"]
    if agent.strip():
        parts.append(f"--agent {shlex.quote(agent.strip())}")
    if status is not None:
        parts.append(f"--status {status.value}")
    parts.append(f"--limit {limit}")
    parts.append(f"--cursor {cursor}")
    return " ".join(parts)


def _show_source(as_json: bool) -> None:
    if not as_json:
        typer.echo("source: server")


def _act(change_id: str, action: str, as_json: bool) -> None:
    resp = api_post(f"{BASE}/{_segment(change_id)}/{action}")
    if resp.status_code != 200:
        _fail(resp)
    _echo_change(resp.json(), as_json)


@settings_change_app.command("confirm")
def confirm(
    change_id: str = typer.Argument(..., help="Id of a pending change"), as_json: bool = typer.Option(False, "--json")
):
    """Apply a change an agent proposed.

    Needs a full-surface personal token (`agnes auth import-token`): the token `agnes auth login` stores
    cannot widen what an agent may do."""
    _act(change_id, "confirm", as_json)


@settings_change_app.command("decline")
def decline(
    change_id: str = typer.Argument(..., help="Id of a pending change"), as_json: bool = typer.Option(False, "--json")
):
    """Decline a change an agent proposed; nothing changes."""
    _act(change_id, "decline", as_json)


@settings_change_app.command("undo")
def undo(
    change_id: str = typer.Argument(..., help="Id of an applied change"), as_json: bool = typer.Option(False, "--json")
):
    """Undo an applied change: the changed settings go back to what they were.

    Needs a full-surface personal token, since going back can widen what an agent may do."""
    _act(change_id, "undo", as_json)


@settings_change_app.command("withdraw")
def withdraw(
    change_id: str = typer.Argument(..., help="Id of a pending change proposed in this chat"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Withdraw a change the agent proposed by mistake in this chat; nothing changes.

    Works only inside the owner's live chat turn that proposed it, with the chat session's credential:
    a person's own token is refused. An applied change is taken back with undo instead."""
    _act(change_id, "withdraw", as_json)
