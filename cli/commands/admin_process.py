"""`agnes admin process` — restart Agnes's own processes (spec 2026-09-29).

CLI counterpart to ``/api/admin/processes``; each subcommand maps 1:1 to one
endpoint:

  - ``restart``  → ``POST /api/admin/processes/restart``
  - ``restarts`` → ``GET  /api/admin/processes/restarts``

A restart is a request, not an action: the addressed processes restart
themselves one at a time, each once the previous one is ready again (the
scheduler within one tick), through their normal graceful shutdown, and each
container's restart policy starts its process again.
"""

from __future__ import annotations

import json

import typer

from cli.client import api_get, api_post, error_detail, error_detail_object

admin_process_app = typer.Typer(help="Restart Agnes's own processes (scheduler, worker, api, gateway)")

_TARGETS = ("scheduler", "worker", "api", "gateway")
_LANES = ("heavy", "light", "extraction", "agent")

_WHAT_RESTARTS = {
    "scheduler": "the scheduler (it re-reads every schedule when it starts)",
    "worker": "every worker process — on a single-process instance that is the whole app, web UI included",
    "api": "every API process — on a single-process instance that is the whole app, web UI included",
    "gateway": "the gateway (chat sessions pause and resume) — on a single-process instance, the whole app",
}


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    if resp.status_code == 429 and isinstance(detail, dict):
        typer.echo(
            f"Error: {detail.get('message')} Try again in {detail.get('retry_after_seconds')}s.",
            err=True,
        )
    elif resp.status_code == 501:
        typer.echo(
            "Error: process restart needs the Postgres app-state backend; on this instance restart the "
            "container from the host (`docker compose restart <service>`).",
            err=True,
        )
    else:
        typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_process_app.command("restart")
def restart(
    target: str = typer.Argument(..., help="scheduler | worker | api | gateway"),
    lane: str | None = typer.Option(
        None,
        "--lane",
        help="Only with `worker`: restart only workers running this lane (heavy|light|extraction|agent).",
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Ask every process of one kind to restart itself.

    For a hung job, cancel its run first, then restart the worker: a job
    abandoned mid-flight is otherwise re-claimed once its lease expires.
    """
    if target not in _TARGETS:
        typer.echo(f"Error: unknown target {target!r} — choose one of: {', '.join(_TARGETS)}", err=True)
        raise typer.Exit(2)
    if lane is not None and (target != "worker" or lane not in _LANES):
        typer.echo(f"Error: --lane applies only to `worker` and must be one of: {', '.join(_LANES)}", err=True)
        raise typer.Exit(2)
    if not yes:
        what = _WHAT_RESTARTS[target] + (f", limited to workers running the {lane} lane" if lane else "")
        typer.confirm(f"Restart {what}?", abort=True)
    resp = api_post("/api/admin/processes/restart", json={"target": target, "lane": lane})
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    req = body.get("request") or {}
    typer.echo(f"Restart requested (id {req.get('id')}): {target}{f' / lane {lane}' if lane else ''}.")
    typer.echo(
        "The addressed processes restart one at a time, each once the previous one is ready again or after five minutes (the scheduler within one tick)."
    )
    if body.get("affects_serving_process"):
        typer.echo(
            "The API process that answered is a target too: on an instance with one API process, expect the server to be unavailable briefly."
        )
    typer.echo("Check progress with: agnes admin process restarts")


@admin_process_app.command("restarts")
def restarts(
    limit: int = typer.Option(20, "--limit", help="How many recent requests to show (1-100)."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Recent restart requests and how each process answered."""
    resp = api_get("/api/admin/processes/restarts", params={"limit": limit})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    proc = body.get("this_process") or {}
    typer.echo(
        f"Answering process: {proc.get('process_id')} roles={','.join(proc.get('roles') or [])}"
        f"{' (single-process)' if proc.get('all_in_one') else ''}"
    )
    rows = body.get("requests") or []
    if not rows:
        typer.echo("No restart requests yet.")
        return
    for req in rows:
        lane = f"/{req['lane']}" if req.get("lane") else ""
        typer.echo(
            f"#{req['id']}  {req['target']}{lane}  requested {req.get('requested_at')} by {req.get('requested_by')}"
        )
        acks = req.get("acks") or []
        if not acks:
            typer.echo("    (no process has answered yet)")
        for ack in acks:
            typer.echo(f"    {ack.get('outcome')}: {ack.get('process_id')} at {ack.get('acknowledged_at')}")
