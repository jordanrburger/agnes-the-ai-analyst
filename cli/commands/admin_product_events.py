from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

from cli.client import api_delete, api_get, api_post, api_put, error_detail, error_detail_object, get_client

admin_product_events_app = typer.Typer(help="Admin: product-event reporting", no_args_is_help=True)

_BASE = "/api/admin/product-events"
_FORMATS = ("ndjson", "csv")


def _fail(resp) -> None:
    if resp.status_code == 501:
        try:
            error = resp.json().get("error")
        except Exception:  # noqa: BLE001
            error = None
        if error == "requires_postgres_backend":
            typer.echo("Error: product events need the Postgres app-state backend (see docs/migrations.md)", err=True)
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


def _read_secret_value(prompt: str) -> str:
    if sys.stdin.isatty():
        return typer.prompt(prompt, hide_input=True)
    return sys.stdin.readline().rstrip("\n")


@admin_product_events_app.command("status")
def status(as_json: bool = typer.Option(False, "--json")):
    """Delivery health of product-event reporting.

    `GET /api/admin/product-events/status`. Server-only: the outbox, the
    delivery state and the vault secrets live in server app-state and are never
    pulled locally; text output ends with `source: server`."""
    resp = api_get(f"{_BASE}/status")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    reason = f" ({body.get('reason')})" if body.get("reason") else ""
    typer.echo(f"enabled={body.get('enabled')} instance={body.get('instance')} delivery={body.get('delivery')}{reason}")
    typer.echo(
        f"endpoint_host={body.get('endpoint_host')} auth_header_set={body.get('auth_header_set')} "
        f"endpoint_secret_set={body.get('endpoint_secret_set')}"
    )
    typer.echo(
        f"queued={body.get('queued')} oldest_pending_at={body.get('oldest_pending_at')} "
        f"rejected={body.get('rejected')} paused={body.get('paused')}"
    )
    typer.echo(
        f"last_flush_at={body.get('last_flush_at')} last_success_at={body.get('last_success_at')} "
        f"last_error={body.get('last_error')}"
    )
    counts = body.get("counts_24h") or {}
    typer.echo("last 24h: " + (" ".join(f"{event}={n}" for event, n in sorted(counts.items())) or "none"))
    typer.echo("source: server")


@admin_product_events_app.command("send-test")
def send_test(as_json: bool = typer.Option(False, "--json")):
    """Post one synthetic product.test event to the receiver now.

    `POST /api/admin/product-events/send-test`. Works while reporting is off;
    exits 1 when the receiver did not accept it."""
    resp = api_post(f"{_BASE}/send-test")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
    else:
        typer.echo(
            f"ok={body.get('ok')} status_code={body.get('status_code')} "
            f"duration_ms={body.get('duration_ms')} error={body.get('error')}"
        )
    if not body.get("ok"):
        raise typer.Exit(1)


@admin_product_events_app.command("export")
def export(
    since: str | None = typer.Option(None, "--since", help="ISO date or datetime; default 30 days ago."),
    until: str | None = typer.Option(None, "--until", help="ISO date or datetime, exclusive; default now."),
    format: str = typer.Option("ndjson", "--format", help="ndjson | csv"),
    as_json: bool = typer.Option(False, "--json", help="Same as --format ndjson."),
    out: Path | None = typer.Option(None, "--out", help="Write to a file instead of stdout."),
):
    """Stream the recorded product events in the receiver's columns.

    `GET /api/admin/product-events/export`. Server-side: the events are never
    pulled locally. `include_person` is applied as it is for delivery."""
    if format not in _FORMATS:
        typer.echo(f"Error: --format must be one of {' | '.join(_FORMATS)}", err=True)
        raise typer.Exit(2)
    if as_json and format != "ndjson":
        typer.echo("Error: --json is --format ndjson; pass only one of them", err=True)
        raise typer.Exit(2)
    params = {"format": format}
    if since:
        params["since"] = since
    if until:
        params["until"] = until
    with get_client(timeout=120.0) as client, client.stream("GET", f"{_BASE}/export", params=params) as resp:
        if resp.status_code != 200:
            resp.read()
            _fail(resp)
        sink = out.open("wb") if out else sys.stdout.buffer
        try:
            for chunk in resp.iter_bytes():
                sink.write(chunk)
        finally:
            if out:
                sink.close()
    if out:
        typer.echo(f"wrote {out}", err=True)


@admin_product_events_app.command("backfill")
def backfill(
    since: str = typer.Option(..., "--since", help="ISO date or datetime to rebuild events from."),
    until: str | None = typer.Option(
        None, "--until", help="ISO date or datetime, exclusive; default and maximum: when reporting went live."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Queue the rebuild of product events from existing history.

    `POST /api/admin/product-events/backfill`. Only history from before
    reporting went live is rebuilt; a re-run adds nothing."""
    params = {"since": since}
    if until:
        params["until"] = until
    resp = api_post(f"{_BASE}/backfill", params=params)
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"queued: job_id={body.get('job_id')}")


def _secret_action(action: str, path: str, label: str, prompt: str) -> None:
    if action == "set":
        value = _read_secret_value(prompt)
        if not value:
            typer.echo(f"Error: no {label} provided", err=True)
            raise typer.Exit(2)
        resp = api_put(path, json={"value": value})
        if resp.status_code != 204:
            _fail(resp)
        typer.echo(f"{label} set")
    elif action == "clear":
        resp = api_delete(path)
        if resp.status_code != 204:
            _fail(resp)
        typer.echo(f"{label} cleared")
    elif action == "status":
        resp = api_get(path)
        if resp.status_code != 200:
            _fail(resp)
        typer.echo(f"has_value={resp.json().get('has_value')}")
    else:
        typer.echo("Error: action must be one of set|clear|status", err=True)
        raise typer.Exit(2)


@admin_product_events_app.command("auth-header")
def auth_header(action: str = typer.Argument(..., help="set | clear | status")):
    """Set, clear or show the receiver's auth header.

    The header is one `Name: value` line. A write-only vault secret: `PUT`/`DELETE`/`GET
    /api/admin/product-events/auth-header`. `set` never takes the value on the
    command line: it prompts with hidden input on a terminal, or reads one line
    from stdin when piped."""
    _secret_action(action, f"{_BASE}/auth-header", "product-events auth header", "Auth header (Name: value)")


@admin_product_events_app.command("endpoint-secret")
def endpoint_secret(action: str = typer.Argument(..., help="set | clear | status")):
    """Set, clear or show the secret path segment of the receiver's URL.

    A write-only vault secret appended to the endpoint as its last path
    segment: `PUT`/`DELETE`/`GET /api/admin/product-events/endpoint-secret`.
    `set` never takes the value on the command line: it prompts with hidden
    input on a terminal, or reads one line from stdin when piped."""
    _secret_action(
        action, f"{_BASE}/endpoint-secret", "product-events endpoint secret", "Endpoint secret (one URL path segment)"
    )


__all__ = ["admin_product_events_app"]
