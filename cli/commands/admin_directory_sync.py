from __future__ import annotations

import json

import typer

from cli.client import api_get, api_post

BASE = "/api/admin/directory/sync"
PROVIDERS = ("entra", "okta", "google")

admin_directory_sync_app = typer.Typer(
    help="Admin: read people's name, manager, title and unit from the identity provider."
)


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


@admin_directory_sync_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Show per identity provider whether sync can read, its last read and counts.

    Sync state lives only on the server, so there is no local copy to choose; the output ends with
    `source: server`.
    """
    resp = api_get(BASE)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    for index, provider in enumerate(body["providers"]):
        if index:
            typer.echo("")
        state = "configured" if provider["configured"] else "not configured"
        typer.echo(f"{provider['label']} ({provider['source']}): {state}")
        typer.echo(f"  Last read: {provider['last_run_at'] or 'never'}")
        typer.echo(f"  Last success: {provider['last_success_at'] or 'never'}")
        counts = provider["counts"]
        typer.echo(
            f"  People {counts['people']}, owned {counts['owned']}, filled {counts['filled']}, "
            f"shadowed {counts['shadowed']}, stale {counts['stale']}"
        )
        if provider["missing_scope"]:
            typer.echo(f"  Missing permission: {provider['missing_scope']}")
        elif provider["last_error"]:
            typer.echo(f"  Last error: {provider['last_error']}")
        if provider["hint"] and (provider["missing_scope"] or provider["last_error"]):
            typer.echo(f"  {provider['hint']}")
    typer.echo("source: server")


@admin_directory_sync_app.command("run")
def run(
    provider: str | None = typer.Option(None, "--provider", help="entra, okta or google; every one when left out"),
    limit: int = typer.Option(100, "--limit", min=1, max=500, help="How many people to read per provider"),
    email: str | None = typer.Option(
        None, "--email", help="Re-read this one person now, even when they were read in the last 15 minutes"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Read signed-in people's names, managers, titles and units now."""
    if provider is not None and provider not in PROVIDERS:
        typer.echo(f"Error: --provider must be one of {', '.join(PROVIDERS)}.", err=True)
        raise typer.Exit(1)
    resp = api_post(f"{BASE}/run", json={"provider": provider, "limit": limit, "email": email}, timeout=90.0)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    again = False
    for row in body["providers"]:
        if row["skipped"]:
            typer.echo(f"{row['provider']}: skipped. {row.get('message') or 'Not connected.'}")
            continue
        typer.echo(
            f"{row['provider']}: read {row['read']}, updated {row['updated']}, unchanged {row['unchanged']}, "
            f"gone {row['gone']}, failed {row['failed']}, not eligible {row['not_eligible']}, "
            f"remaining {row['remaining']}, blocked {row.get('blocked', 0)}"
        )
        if row["missing_scope"]:
            typer.echo(f"  Missing permission: {row['missing_scope']}")
        if row.get("message"):
            typer.echo(f"  {row['message']}")
        stalled = bool(row.get("blocked")) and not (row["updated"] or row["unchanged"] or row["gone"])
        again = again or (bool(row["remaining"]) and not stalled)
    if body["timed_out"]:
        typer.echo("The run stopped at its time limit.")
    if again:
        typer.echo("Run it again to continue.")
