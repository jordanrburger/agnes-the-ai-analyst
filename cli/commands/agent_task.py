"""`agnes agent task` — the tasks an agent keeps for its owner.

Thin wrapper over ``app/api/agent_tasks.py``:

  - ``list <agent>``    -> ``GET  /api/v1/agents/{agent}/tasks``
  - ``cancel <task>``   -> ``POST /api/v1/agent-tasks/{task}/cancel``
  - ``retry <task>``    -> ``POST /api/v1/agent-tasks/{task}/retry``

Needs the owner's own sign-in or personal access token; an agent's own token is refused.
"""

from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_get, api_post
from cli.error_render import render_error

task_app = typer.Typer(help="List, cancel and retry the tasks an agent keeps for its owner")

_STATES = ("queued", "running", "waiting_for_answer", "done", "failed", "cancelled")
_STATE_HELP = "Only this state; repeatable: " + ", ".join(_STATES)


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/agents"), err=True)
    raise typer.Exit(1)


def _task_segment(task_id: str) -> str:
    value = task_id.strip()
    if not value or "/" in value or "\\" in value or value in (".", ".."):
        typer.echo(f"Invalid task id: {value!r}. List an agent's tasks with: agnes agent task list <agent>", err=True)
        raise typer.Exit(2)
    return quote(value, safe="")


def _print_task(row: dict) -> None:
    typer.echo(f"{row['id']}  {row['state']:<18} {row['label']}")
    if row.get("end_code"):
        typer.echo(f"    ended: {row['end_code']}")
    if row["state"] == "failed":
        typer.echo(f"    retry with: agnes agent task retry {row['id']}")


@task_app.command("list")
def list_tasks(
    agent: str = typer.Argument(..., help="Agent slug or id"),
    state: list[str] | None = typer.Option(None, "--state", help=_STATE_HELP),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List an agent's tasks, newest first."""
    from cli.commands.agent import _pause_target

    agent_ref = _pause_target(agent)
    params: dict = {"limit": limit}
    if state:
        params["state"] = list(state)
    resp = api_get(f"/api/v1/agents/{agent_ref}/tasks", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No tasks.")
        return
    for row in rows:
        _print_task(row)
    if body.get("has_more"):
        typer.echo(f"More tasks exist; raise --limit (now {limit}).")


@task_app.command("cancel")
def cancel_task(
    task_id: str = typer.Argument(..., help="Task id, as `agnes agent task list` shows it"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Cancel a task and stop the run working on it. The task is never retried."""
    resp = api_post(f"/api/v1/agent-tasks/{_task_segment(task_id)}/cancel")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Task {body['id']} is {body['state']}.")


@task_app.command("retry")
def retry_task(
    task_id: str = typer.Argument(..., help="Id of a failed task"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Queue a failed task again; a new run starts it within a minute or so."""
    resp = api_post(f"/api/v1/agent-tasks/{_task_segment(task_id)}/retry")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Task {body['id']} is {body['state']} and will start in a new run.")
