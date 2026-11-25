from __future__ import annotations

import json
from enum import StrEnum
from urllib.parse import quote

import typer

from cli.client import api_get, api_put
from cli.error_render import render_error

approval_level_app = typer.Typer(help="How much your agents may do without asking you.")

LEVEL_TEXT = {
    "ask": "always ask",
    "except_critical": "everything except critical actions",
    "everything": "everything, also in unattended runs",
}


class LevelChoice(StrEnum):
    ask = "ask"
    except_critical = "except_critical"
    everything = "everything"
    default = "default"


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/profile"), err=True)
    raise typer.Exit(1)


def _agent_id(agent: str) -> str:
    from cli.commands.agent import _resolve_agent

    return quote(str(_resolve_agent(agent.strip())["id"]), safe="")


def _echo_json(body: object) -> None:
    typer.echo(json.dumps(body, indent=2, default=str, ensure_ascii=False))


def _echo(body: dict, as_json: bool) -> None:
    if as_json:
        _echo_json({**body, "source": "server"})
        return
    if "agent_id" in body:
        own = LEVEL_TEXT.get(body.get("level") or "", "your default")
        typer.echo(f"For this agent: {own}. Applies now: {LEVEL_TEXT[body['effective']]}.")
    else:
        typer.echo(f"Your default: {LEVEL_TEXT[body['level']]}.")
        if body.get("effective") and body["effective"] != body["level"]:
            typer.echo(f"Applies now: {LEVEL_TEXT[body['effective']]}.")
    if body.get("limit"):
        typer.echo(f"Your admin allows at most: {LEVEL_TEXT[body['limit']]}.")
    typer.echo("source: server")


@approval_level_app.command("show")
def show(
    agent: str = typer.Option("", "--agent", help="One agent (slug or id) instead of your default"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show your default approval level, or the one that applies to one agent.

    Your approval levels are kept only in Agnes, never on your computer, so there is no --scope;
    output ends with `source: server`."""
    path = "/api/me/preferences/approval-level"
    if agent.strip():
        path += f"/agents/{_agent_id(agent)}"
    resp = api_get(path)
    if resp.status_code != 200:
        _fail(resp)
    _echo(resp.json(), as_json)


@approval_level_app.command("set")
def set_level(
    level: LevelChoice = typer.Argument(..., help="ask, except_critical, everything; `default` clears an agent's own"),
    agent: str = typer.Option("", "--agent", help="One agent (slug or id) instead of your default"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Choose how much your agents may do without asking.

    Needs a full-surface personal token (`agnes auth import-token`): the token `agnes auth login` stores
    cannot raise what agents may do."""
    if not agent.strip():
        if level is LevelChoice.default:
            typer.echo("`default` only clears one agent's own level; pass --agent.", err=True)
            raise typer.Exit(2)
        resp = api_put("/api/me/preferences/approval-level", json={"level": level.value})
    else:
        value = None if level is LevelChoice.default else level.value
        resp = api_put(f"/api/me/preferences/approval-level/agents/{_agent_id(agent)}", json={"level": value})
    if resp.status_code != 200:
        _fail(resp)
    _echo(resp.json(), as_json)
