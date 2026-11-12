from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

from cli.client import api_delete, api_get, api_post, api_put, error_detail, error_detail_object
from cli.lib.user_input import read_user_text

admin_ops_export_app = typer.Typer(help="Admin: ops export to Keboola Storage", no_args_is_help=True)

_BASE = "/api/admin/ops-export"


def _fail(resp) -> None:
    if resp.status_code == 501:
        try:
            error = resp.json().get("error")
        except Exception:  # noqa: BLE001
            error = None
        if error == "requires_postgres_backend":
            typer.echo("Error: the ops export needs the Postgres app-state backend (see docs/migrations.md)", err=True)
            raise typer.Exit(1)
    detail = error_detail_object(resp)
    if isinstance(detail, dict):
        typer.echo(
            f"Error: {detail.get('message') or detail.get('error') or error_detail(resp)} (HTTP {resp.status_code})",
            err=True,
        )
        if detail.get("hint"):
            typer.echo(f"  hint: {detail['hint']}", err=True)
    else:
        typer.echo(f"Error: {error_detail(resp)} (HTTP {resp.status_code})", err=True)
    raise typer.Exit(1)


def _read_token(token_file: Path | None) -> str:
    if token_file is not None:
        value = read_user_text(token_file).strip()
    elif sys.stdin.isatty():
        value = typer.prompt("Storage token", hide_input=True).strip()
    else:
        value = sys.stdin.readline().strip()
    if not value:
        typer.echo("Error: no Storage token provided", err=True)
        raise typer.Exit(2)
    return value


def _print_status(body: dict) -> None:
    typer.echo(f"state={body.get('state')} enabled={body.get('enabled')} instance={body.get('instance')}")
    typer.echo(
        f"endpoint_host={body.get('endpoint_host')} bucket={body.get('bucket')} project_id={body.get('project_id')} "
        f"token_set={body.get('token_set')} provisioned_at={body.get('provisioned_at')}"
    )
    typer.echo(
        f"last_attempt_at={body.get('last_attempt_at')} last_success_at={body.get('last_success_at')} "
        f"next_due_at={body.get('next_due_at')}"
    )
    typer.echo(
        f"consecutive_failures={body.get('consecutive_failures')} paused={body.get('paused')} "
        f"last_error_class={body.get('last_error_class')}"
    )
    tables = body.get("tables") or {}
    counts: dict[str, int] = {}
    for outcome in tables.values():
        key = str(outcome.get("status"))
        counts[key] = counts.get(key, 0) + 1
    typer.echo("tables: " + (" ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "none"))
    for name, outcome in tables.items():
        if outcome.get("status") == "failed":
            typer.echo(
                f"  failed {name}: step={outcome.get('step')} class={outcome.get('error_class')} "
                f"http={outcome.get('http_status')}"
            )
    typer.echo("source: server")


@admin_ops_export_app.command("status")
def status(as_json: bool = typer.Option(False, "--json")):
    """State of the ops export: last run, failure streak and per-table outcome.

    `GET /api/admin/ops-export/status`. Server-only: the state lives in server
    app-state; text output ends with `source: server`."""
    resp = api_get(f"{_BASE}/status")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    _print_status(body)


@admin_ops_export_app.command("run")
def run(
    days: int | None = typer.Option(
        None, "--days", min=1, max=90, help="Days of the daily tables and recent rows to re-send."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Queue an export run now, ahead of its schedule.

    `POST /api/admin/ops-export/runs`. `--days` widens the window re-sent for the
    daily tables and the recent rows; without it each table's own window applies."""
    resp = api_post(f"{_BASE}/runs", params={"days": days} if days else None)
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"queued: job_id={body.get('job_id')}")


@admin_ops_export_app.command("token")
def token(
    action: str = typer.Argument(..., help="set | clear | status"),
    token_file: Path | None = typer.Option(
        None, "--token-file", exists=True, dir_okay=False, help="File holding the token (for `set`)."
    ),
):
    """Set, clear or show the Storage token of the ops export.

    A write-only vault secret: `PUT`/`DELETE`/`GET /api/admin/ops-export/token`.
    `set` never takes the value on the command line: it reads `--token-file`,
    prompts with hidden input on a terminal, or reads one line from stdin when
    piped. `clear` also switches the export off for good."""
    if action == "set":
        resp = api_put(f"{_BASE}/token", json={"value": _read_token(token_file)})
        if resp.status_code != 204:
            _fail(resp)
        typer.echo("ops export token set")
    elif action == "clear":
        resp = api_delete(f"{_BASE}/token")
        if resp.status_code != 204:
            _fail(resp)
        typer.echo("ops export token cleared; the export is switched off")
    elif action == "status":
        resp = api_get(f"{_BASE}/token")
        if resp.status_code != 200:
            _fail(resp)
        typer.echo(f"has_value={resp.json().get('has_value')}")
    else:
        typer.echo("Error: action must be one of set|clear|status", err=True)
        raise typer.Exit(2)


@admin_ops_export_app.command("setup")
def setup(
    endpoint: str = typer.Option(..., "--endpoint", help="https://connection.<stack>"),
    bucket: str = typer.Option(..., "--bucket", help="Storage bucket id, for example in.c-<name>."),
    instance_slug: str = typer.Option(..., "--instance-slug", help="Name every exported row carries."),
    project_id: str = typer.Option(
        "", "--project-id", help="Storage project id (digits); required with a personal access token (kbc_pat_...)."
    ),
    token_file: Path | None = typer.Option(
        None, "--token-file", exists=True, dir_okay=False, help="File holding the Storage token."
    ),
    interval_hours: int | None = typer.Option(None, "--interval-hours", min=1, max=168),
    product_events: bool = typer.Option(
        False,
        "--product-events",
        help="Also turn product events on, delivered to the table agnes_event, unless product_events.enabled was set.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Configure the ops export by hand on this instance.

    `POST /api/admin/ops-export/setup`: the by-hand twin of the operator's
    provisioning call, usable once (an instance that is already provisioned
    answers `already_provisioned`; only the operator's provisioning call
    re-points it). Writes the destination settings and the token, marks the
    instance provisioned and queues the first run. It turns the export on only
    when `ops_export.enabled` was never set; an explicit `false` is kept
    (exit 1, `opted_out`). The token is read from `--token-file`, a hidden
    prompt or stdin, never from the command line."""
    payload: dict = {"endpoint": endpoint, "bucket": bucket, "instance_slug": instance_slug, "project_id": project_id}
    if interval_hours is not None:
        payload["interval_hours"] = interval_hours
    if product_events:
        payload["product_events"] = True
    payload["token"] = _read_token(token_file)
    resp = api_post(f"{_BASE}/setup", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"configured: enabled_by_setup={body.get('enabled_by_provision')} job_id={body.get('job_id')}")
    _print_status(body.get("status") or {})


__all__ = ["admin_ops_export_app"]
