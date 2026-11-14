from __future__ import annotations

import json
import sys
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put

BASE = "/api/admin/directory/sources"
KINDS = {"workday": "hris:workday", "personio": "hris:personio", "scim": "scim"}

admin_directory_source_app = typer.Typer(help="Admin: manage HR and SCIM directory sources.")
webhook_app = typer.Typer(help="Admin: the Personio webhook of a source.")


def _fail(resp) -> None:
    try:
        body = resp.json()
        msg = body.get("detail") or body.get("error") or resp.text
    except (ValueError, AttributeError):
        msg = resp.text
    if isinstance(msg, dict):
        msg = msg.get("message") or msg.get("error") or resp.text
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


def _path(source: str, suffix: str = "") -> str:
    return f"{BASE}/{quote(source, safe='')}{suffix}"


def _read_secret(label: str) -> str:
    if sys.stdin.isatty():
        return typer.prompt(label, hide_input=True)
    value = sys.stdin.read().strip()
    if not value:
        typer.echo("Error: nothing was read from standard input.", err=True)
        raise typer.Exit(1)
    return value


def _show(body: dict) -> None:
    typer.echo(f"{body['name']} ({body['kind']}), source order {body['rank']}")
    for key in ("base_url", "tenant", "username", "client_id", "company_id", "delivery", "daily_check_at"):
        if body.get(key):
            typer.echo(f"  {key}: {body[key]}")
    typer.echo(f"  secret set: {'yes' if body['secret_set'] else 'no'}")
    if body["kind"] == "hris:personio":
        typer.echo(
            f"  webhook secret set: {'yes' if body['webhook_secret_set'] else 'no'}; webhook: {body.get('webhook_id') or 'none'}"
        )
        if body.get("events_24h"):
            typer.echo(f"  deliveries in 24 hours: {body['events_24h']}")
    if body.get("scim_endpoint"):
        typer.echo(f"  SCIM endpoint: {body['scim_endpoint']} ({body['scim_users']} users)")
    typer.echo(f"  people: {body['row_count']}, waiting under Unmatched: {body['unmatched']}")
    typer.echo(f"  last read: {body.get('last_sweep_at') or 'never'}")
    if body.get("last_error"):
        typer.echo(f"  last error: {body['last_error_message'] or body['last_error']}")


@admin_directory_source_app.command("add")
def add(
    name: str = typer.Argument(..., help="Name of the source: lowercase letters, digits and hyphens"),
    kind: str = typer.Option(..., "--kind", help="workday, personio or scim"),
    base_url: str | None = typer.Option(
        None, "--base-url", help="HTTPS address of the vendor's API (Workday requires it)"
    ),
    tenant: str | None = typer.Option(None, "--tenant", help="Workday tenant"),
    username: str | None = typer.Option(None, "--username", help="Workday Integration System User, name@tenant"),
    client_id: str | None = typer.Option(None, "--client-id", help="Personio API client id"),
    company_id: str | None = typer.Option(None, "--company-id", help="Personio company id"),
    interval_minutes: int | None = typer.Option(
        None, "--interval-minutes", min=5, max=10080, help="Workday: minutes between reads"
    ),
    delivery: str | None = typer.Option(None, "--delivery", help="Personio: webhook (default) or daily"),
    daily_check_at: str | None = typer.Option(
        None, "--daily-check-at", help="Personio: UTC time of the daily check, 03:00 by default"
    ),
    show_future_hires: bool | None = typer.Option(
        None, "--show-future-hires/--hide-future-hires", help="Show people before their start date"
    ),
    rank: int | None = typer.Option(None, "--rank", min=1, help="Position in the source order"),
    secret_stdin: bool = typer.Option(
        False, "--secret-stdin", help="Read the password or client secret from standard input"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Add a Workday, Personio or SCIM source."""
    full_kind = KINDS.get(kind, kind)
    if full_kind not in KINDS.values():
        typer.echo(f"Error: --kind must be one of {', '.join(KINDS)}.", err=True)
        raise typer.Exit(1)
    body: dict = {
        "name": name,
        "kind": full_kind,
        "base_url": base_url,
        "tenant": tenant,
        "username": username,
        "client_id": client_id,
        "company_id": company_id,
        "interval_minutes": interval_minutes,
        "delivery": delivery,
        "daily_check_at": daily_check_at,
        "show_future_hires": show_future_hires,
        "rank": rank,
    }
    if secret_stdin:
        body["secret"] = _read_secret("Secret")
    resp = api_post(BASE, json={k: v for k, v in body.items() if v is not None})
    if resp.status_code != 201:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"Added {result['name']}.")
    _show(result)


@admin_directory_source_app.command("show")
def show(
    name: str = typer.Argument(..., help="Name of the source"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show a source and its last read.

    Settings, whether its secrets are set, the last read and the last error.
    """
    resp = api_get(_path(name))
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _show(body)


@admin_directory_source_app.command("update")
def update(
    name: str = typer.Argument(..., help="Name of the source"),
    base_url: str | None = typer.Option(None, "--base-url"),
    tenant: str | None = typer.Option(None, "--tenant"),
    username: str | None = typer.Option(None, "--username"),
    client_id: str | None = typer.Option(None, "--client-id"),
    company_id: str | None = typer.Option(None, "--company-id"),
    interval_minutes: int | None = typer.Option(None, "--interval-minutes", min=5, max=10080),
    delivery: str | None = typer.Option(None, "--delivery", help="webhook or daily"),
    daily_check_at: str | None = typer.Option(None, "--daily-check-at"),
    show_future_hires: bool | None = typer.Option(None, "--show-future-hires/--hide-future-hires"),
    rank: int | None = typer.Option(None, "--rank", min=1),
) -> None:
    """Change the settings or the place in the source order of a source."""
    body = {
        "base_url": base_url,
        "tenant": tenant,
        "username": username,
        "client_id": client_id,
        "company_id": company_id,
        "interval_minutes": interval_minutes,
        "delivery": delivery,
        "daily_check_at": daily_check_at,
        "show_future_hires": show_future_hires,
        "rank": rank,
    }
    chosen = {k: v for k, v in body.items() if v is not None}
    if not chosen:
        typer.echo("Error: name at least one setting to change.", err=True)
        raise typer.Exit(1)
    resp = api_patch(_path(name), json=chosen)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Updated {name}.")


@admin_directory_source_app.command("secret")
def secret(name: str = typer.Argument(..., help="Name of the Workday or Personio source")) -> None:
    """Set the password or client secret of a source.

    It is read from the prompt or standard input and never shown again.
    """
    resp = api_put(_path(name, "/secret"), json={"secret": _read_secret("Secret")})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"The secret of {name} is stored.")


@admin_directory_source_app.command("test")
def test(
    name: str = typer.Argument(..., help="Name of the source"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Read five people without storing them.

    On failure it shows the vendor's own error text.
    """
    resp = api_post(_path(name, "/test"), timeout=120.0)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["ok"]:
        error = body["error"]
        typer.echo(f"Failed: {error.get('message') or error['code']}")
        if error.get("missing_scope"):
            typer.echo(f"  Grant: {error['missing_scope']}")
        raise typer.Exit(1)
    if body.get("scim_endpoint"):
        typer.echo(f"SCIM endpoint {body['scim_endpoint']}, {body['scim_users']} users pushed so far.")
        return
    typer.echo(f"Read {len(body['people'])} people in {body['requests']} requests; nothing was stored.")
    for person in body["people"]:
        unit = " / ".join(person["unit"]) if person["unit"] else "-"
        typer.echo(
            f"  {person['email'] or '-'}  {person['name'] or '-'}  {person['title'] or '-'}  {unit}  [{person['status']}]"
        )


@admin_directory_source_app.command("sweep")
def sweep(
    name: str = typer.Argument(..., help="Name of the HR source"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Read an HR source in full now (Personio: run the daily check)."""
    resp = api_post(_path(name, "/sweep"), timeout=240.0)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(
        f"{name}: read {body['read']}, created {body['created']}, updated {body['updated']}, "
        f"unchanged {body['unchanged']}, gone {body['gone']}, unmatched {body['unmatched']}, failed {body['failed']}"
    )
    if body.get("message"):
        typer.echo(f"  {body['message']}")
    if body.get("missing_scope"):
        typer.echo(f"  Grant: {body['missing_scope']}")


@admin_directory_source_app.command("token")
def token(
    name: str = typer.Argument(..., help="Name of the SCIM source"),
    expires_in_days: int = typer.Option(365, "--expires-in-days", min=1, max=730),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Issue the bearer token for a SCIM source.

    It is shown once and replaces the earlier one.
    """
    resp = api_post(_path(name, "/scim-token"), json={"expires_in_days": expires_in_days})
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"SCIM endpoint: {body['scim_endpoint']}")
    typer.echo(f"Expires: {body['expires_at']}")
    typer.echo("Token (shown once):")
    typer.echo(body["token"])


@webhook_app.command("register")
def webhook_register(name: str = typer.Argument(..., help="Name of the Personio source")) -> None:
    """Register Agnes's receiver with Personio and ping it."""
    resp = api_post(_path(name, "/webhook"), timeout=120.0)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    typer.echo(f"Registered {body['webhook_id']} for {body['url']}.")
    if body.get("is_delivered") is not None:
        typer.echo(f"Ping: {'delivered' if body['is_delivered'] else 'not delivered'} (HTTP {body['status_code']}).")
    elif body.get("message"):
        typer.echo(f"Ping failed: {body['message']}")


@webhook_app.command("remove")
def webhook_remove(name: str = typer.Argument(..., help="Name of the Personio source")) -> None:
    """Remove the webhook; the daily check keeps working."""
    resp = api_delete(_path(name, "/webhook"))
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("The webhook is removed.")


@webhook_app.command("rotate")
def webhook_rotate(name: str = typer.Argument(..., help="Name of the Personio source")) -> None:
    """Rotate the signing secret; Personio signs with both for 7 days."""
    resp = api_post(_path(name, "/webhook/rotate"), timeout=60.0)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo("The signing secret is rotated and stored.")


@webhook_app.command("ping")
def webhook_ping(name: str = typer.Argument(..., help="Name of the Personio source")) -> None:
    """Ask Personio to ping the receiver."""
    resp = api_post(_path(name, "/webhook/ping"), timeout=60.0)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    typer.echo(f"Ping: {'delivered' if body['is_delivered'] else 'not delivered'} (HTTP {body['status_code']}).")


@webhook_app.command("redeliver")
def webhook_redeliver(
    name: str = typer.Argument(..., help="Name of the Personio source"),
    since: str = typer.Option(..., "--since", help="Resend events since this ISO time, at most 30 days back"),
) -> None:
    """Ask Personio to resend events; duplicates change nothing."""
    resp = api_post(_path(name, "/webhook/redeliver"), json={"since": since}, timeout=60.0)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Personio resends {resp.json()['total']} events.")


admin_directory_source_app.add_typer(webhook_app, name="webhook")
