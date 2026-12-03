from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

from cli.client import api_delete, api_get, api_post, api_put, error_detail, error_detail_object
from cli.lib.user_input import read_user_text

admin_mirror_app = typer.Typer(help="Copy sessions and Brain knowledge from a source instance.", no_args_is_help=True)
sample_app = typer.Typer(help="Release copied sessions for a deliberate paid re-run.", no_args_is_help=True)
admin_mirror_app.add_typer(sample_app, name="sample")

_BASE = "/api/admin/instance-mirror"


def _clean(value: object) -> str:
    return "".join(ch for ch in str(value) if ch == "\t" or (ch.isprintable() and ch not in "\r\n"))


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("error") or error_detail(resp)
    else:
        message = error_detail(resp)
    typer.echo(f"Error: {_clean(message)} (HTTP {resp.status_code})", err=True)
    raise typer.Exit(1)


def _read_token(token_file: Path | None) -> str:
    if token_file is not None:
        value = read_user_text(token_file).strip()
    elif sys.stdin.isatty():
        value = typer.prompt("Source token", hide_input=True).strip()
    else:
        value = sys.stdin.readline().strip()
    if not value:
        typer.echo("Error: no source token provided", err=True)
        raise typer.Exit(2)
    return value


def _print_status(body: dict) -> None:
    typer.echo(
        f"configured={body.get('configured')} source_url={body.get('source_url')} "
        f"has_token={body.get('has_token')} interval_minutes={body.get('interval_minutes')}"
    )
    if body.get("source_url_error"):
        typer.echo(f"source_url_error={_clean(body['source_url_error'])}")
    typer.echo(f"since={_clean(body.get('since') or 'all history')}")
    if body.get("since_error"):
        typer.echo(f"since_error={_clean(body['since_error'])}")
    typer.echo(f"last_sync_at={body.get('last_sync_at')} last_reconcile_at={body.get('last_reconcile_at')}")
    people = body.get("people") or {}
    typer.echo(f"people mapped={people.get('mapped')} created={people.get('created')} sample={body.get('sample')}")
    typer.echo("copies: " + " ".join(f"{name}={count}" for name, count in (body.get("copies") or {}).items()))
    for run in body.get("runs") or []:
        line = f"  {run.get('started_at')} {run.get('kind')} {run.get('status')} trigger={run.get('trigger')}"
        if run.get("error"):
            line += f" error={_clean(run['error'])}"
        typer.echo(line)
    typer.echo("source: server")


@admin_mirror_app.command("status")
def status(as_json: bool = typer.Option(False, "--json")):
    """Show the mirror's configuration, copies per kind and last runs.

    `GET /api/admin/instance-mirror/status`. Server-only: the state lives in
    server app-state; text output ends with `source: server`."""
    resp = api_get(f"{_BASE}/status")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    _print_status(body)


@admin_mirror_app.command("run")
def run(
    reconcile: bool = typer.Option(False, "--reconcile", help="Also delete copies the source no longer lists."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Queue a sync now, ahead of its schedule.

    `POST /api/admin/instance-mirror/runs`."""
    resp = api_post(f"{_BASE}/runs", json={"reconcile": reconcile})
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"queued: job_id={body.get('job_id')}")


@admin_mirror_app.command("reset")
def reset(
    yes: bool = typer.Option(False, "--yes", help="Confirm deleting every copy."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Delete every copy on this instance and copy everything again.

    `POST /api/admin/instance-mirror/runs` with `reset`. People and groups the
    mirror created stay; this instance's own sessions and knowledge are untouched."""
    if not yes:
        typer.confirm("Delete every copied session and Brain row on this instance?", abort=True)
    resp = api_post(f"{_BASE}/runs", json={"reset": True})
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"reset queued: job_id={body.get('job_id')}")


@sample_app.command("add")
def sample_add(
    threads: list[str] = typer.Argument(..., help="Copied sessions as <source>:<thread id>, source chat or analyst."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Let the Brain's paid steps run on these copied sessions.

    `POST /api/admin/instance-mirror/sample`."""
    resp = api_post(f"{_BASE}/sample", json={"threads": threads})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"released={body.get('released')} sample={body.get('sample')}")


@sample_app.command("clear")
def sample_clear(as_json: bool = typer.Option(False, "--json")):
    """Put every released copy back behind the cost gate.

    `DELETE /api/admin/instance-mirror/sample`."""
    resp = api_delete(f"{_BASE}/sample")
    if resp.status_code != 204:
        _fail(resp)
    if as_json:
        typer.echo(json.dumps({"cleared": True}))
        return
    typer.echo("sample cleared")


@admin_mirror_app.command("token")
def token(
    action: str = typer.Argument(..., help="set | clear | status"),
    token_file: Path | None = typer.Option(
        None, "--token-file", exists=True, dir_okay=False, help="File holding the token (for `set`)."
    ),
):
    """Set, clear or show the source instance's service account token.

    A write-only vault secret: `PUT`/`DELETE`/`GET /api/admin/instance-mirror/token`.
    `set` never takes the value on the command line: it reads `--token-file`,
    prompts with hidden input on a terminal, or reads one line from stdin."""
    if action == "set":
        resp = api_put(f"{_BASE}/token", json={"value": _read_token(token_file)})
        if resp.status_code != 204:
            _fail(resp)
        typer.echo("instance mirror token set")
    elif action == "clear":
        resp = api_delete(f"{_BASE}/token")
        if resp.status_code != 204:
            _fail(resp)
        typer.echo("instance mirror token cleared; the mirror stops")
    elif action == "status":
        resp = api_get(f"{_BASE}/token")
        if resp.status_code != 200:
            _fail(resp)
        typer.echo(f"has_value={resp.json().get('has_value')}")
    else:
        typer.echo("Error: action must be one of set|clear|status", err=True)
        raise typer.Exit(2)


__all__ = ["admin_mirror_app"]
