"""`agnes admin jobs` — CLI over the wave-2B job queue (spec §3.3, Task 5).

CLI counterpart to the ``/api/jobs`` surface. Each subcommand maps 1:1 to
one HTTP endpoint:

  - ``enqueue`` → ``POST /api/jobs``
  - ``show``    → ``GET  /api/jobs/{job_id}``
  - ``list``    → ``GET  /api/jobs``

``enqueue --payload`` takes inline JSON (or ``@path/to.json`` to read from
disk), following the same ``@file`` convention as ``agnes admin
register-table --query``/``--where-filters-json``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from cli.client import api_get, api_post
from cli.lib.user_input import read_user_file

admin_jobs_app = typer.Typer(help="Job queue admin (wave-2B worker runtime)")


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:
        body = {}
    detail = body.get("detail") if isinstance(body, dict) else None
    msg = (
        detail
        if isinstance(detail, str)
        else (json.dumps(detail) if detail is not None else (resp.text or f"HTTP {resp.status_code}"))
    )
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


def _print_job(job: dict) -> None:
    typer.echo(f"  id:              {job.get('id')}")
    typer.echo(f"  kind:            {job.get('kind')}")
    typer.echo(f"  status:          {job.get('status')}")
    typer.echo(f"  priority:        {job.get('priority')}")
    typer.echo(f"  attempts:        {job.get('attempts')}/{job.get('max_attempts')}")
    if job.get("idempotency_key"):
        typer.echo(f"  idempotency_key: {job.get('idempotency_key')}")
    if job.get("error"):
        typer.echo(f"  error:           {job.get('error')}")
    typer.echo(f"  created_at:      {job.get('created_at')}")
    if job.get("started_at"):
        typer.echo(f"  started_at:      {job.get('started_at')}")
    if job.get("finished_at"):
        typer.echo(f"  finished_at:     {job.get('finished_at')}")
    typer.echo(f"  payload:         {json.dumps(job.get('payload') or {})}")
    result = (job.get("payload") or {}).get("result")
    waiting = result.get("waiting_for_disk") if isinstance(result, dict) else None
    if waiting:
        typer.echo(f"  waiting for disk: {', '.join(waiting)}")


@admin_jobs_app.command("enqueue")
def enqueue(
    kind: str = typer.Argument(..., help="Registered job kind (see server error for the live list if unknown)"),
    payload: str = typer.Option(
        "",
        "--payload",
        help="JSON payload object. Inline JSON or @path/to.json.",
    ),
    idempotency_key: Optional[str] = typer.Option(
        None,
        "--idempotency-key",
        help="Dedup key: a matching queued/running job is returned unchanged instead of duplicated.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Enqueue a job.

    Fails with a 400 listing registered kinds if `kind` is unknown.
    """
    payload_dict: dict = {}
    if payload:
        text = payload
        if payload.startswith("@"):
            p = Path(payload[1:])
            if not p.exists():
                typer.echo(f"Error: payload file not found: {p}", err=True)
                raise typer.Exit(2)
            text = read_user_file(p)
        try:
            payload_dict = json.loads(text)
        except json.JSONDecodeError as e:
            typer.echo(f"Error: --payload is not valid JSON: {e}", err=True)
            raise typer.Exit(2) from e

    body: dict = {"kind": kind, "payload": payload_dict}
    if idempotency_key:
        body["idempotency_key"] = idempotency_key

    resp = api_post("/api/jobs", json=body)
    if resp.status_code != 202:
        _fail(resp)
    job = resp.json()["job"]
    if as_json:
        typer.echo(json.dumps(job, indent=2))
        return
    typer.echo(f"Enqueued job {job['id']} (kind={job['kind']}, status={job['status']})")


@admin_jobs_app.command("show")
def show(
    job_id: str = typer.Argument(..., help="Job id"),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Show one job's full detail."""
    resp = api_get(f"/api/jobs/{job_id}")
    if resp.status_code == 404:
        typer.echo(f"Job not found: {job_id}", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    job = resp.json()["job"]
    if as_json:
        typer.echo(json.dumps(job, indent=2))
        return
    _print_job(job)


@admin_jobs_app.command("list")
def list_jobs(
    status: Optional[str] = typer.Option(None, "--status", help="Filter by status (queued|running|done|failed)"),
    kind: Optional[str] = typer.Option(None, "--kind", help="Filter by job kind"),
    limit: int = typer.Option(50, "--limit", help="Max rows to return"),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """List jobs, most recent first."""
    params: dict = {"limit": limit}
    if status:
        params["status"] = status
    if kind:
        params["kind"] = kind
    resp = api_get("/api/jobs", params=params)
    if resp.status_code != 200:
        _fail(resp)
    jobs = resp.json()["jobs"]
    if as_json:
        typer.echo(json.dumps(jobs, indent=2))
        return
    typer.echo(f"Jobs: {len(jobs)}")
    if not jobs:
        return
    typer.echo(f"{'ID':<34}  {'KIND':<20}  {'STATUS':<10}  {'ATTEMPTS':<10}  CREATED")
    for j in jobs:
        typer.echo(
            f"{j['id']:<34}  {j['kind']:<20}  {j['status']:<10}  "
            f"{j['attempts']}/{j['max_attempts']:<8}  {j.get('created_at', '')}"
        )


@admin_jobs_app.command("scheduled")
def scheduled_jobs(
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """List Agnes's built-in jobs with their schedule, last run and last failure.

    One row per scheduler row, grouped by area; admins only. Server-only: the
    rows and their runs are the server's own state, never pulled to this
    machine, so there is no --scope.
    """
    resp = api_get("/api/admin/scheduler/jobs")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "origin": "server"}, indent=2))
        return
    if not body.get("reported"):
        typer.echo("The scheduler has not reported its jobs yet.")
        typer.echo("source: server")
        return
    if body.get("stale"):
        typer.echo(f"The scheduler last reported at {body.get('seen_at')}; it may be down.")
    rows = body.get("rows") or []
    typer.echo(f"Built-in jobs: {len(rows)}")
    typer.echo(f"{'AREA':<22}  {'JOB':<36}  {'SCHEDULE':<16}  {'LAST RUN':<26}  RESULT")
    for row in rows:
        result = row.get("last_result") or {}
        outcome = result.get("state") or "-"
        if row.get("problem"):
            outcome = f"{outcome} (open problem: {row['problem'].get('title')})"
        typer.echo(
            f"{row.get('area', ''):<22}  {row.get('label', ''):<36}  {row.get('schedule', ''):<16}  "
            f"{row.get('last_run_at') or '-':<26}  {outcome}"
        )
        failure = row.get("last_failure")
        if failure:
            error = " ".join(str(failure.get("error") or "").split())
            clipped = error[:117] + "..." if len(error) > 120 else error
            typer.echo(f"{'':<24}last failure {failure.get('at')}: {clipped}")
    typer.echo("source: server")
