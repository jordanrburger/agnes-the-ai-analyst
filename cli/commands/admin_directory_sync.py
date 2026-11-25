from __future__ import annotations

import json

import typer

from cli.client import api_get, api_post

BASE = "/api/admin/directory/sync"
PROVIDERS = ("entra", "okta", "google")

admin_directory_sync_app = typer.Typer(help="Admin: sweep the identity providers for people, renames and departures.")


NEEDS_YOU = ("missing_permission", "partial")


def needed_permissions(provider: dict) -> list[str]:
    names: list[str] = []
    for part in (provider.get("groups"), provider.get("people")):
        if part and part.get("state") in NEEDS_YOU:
            name = part.get("missing_permission") or "a read permission"
            if name not in names:
                names.append(name)
    return [name for name in names if not any(name != other and name in other for other in names)]


def _part_lines(provider: dict) -> list[str]:
    parts = (provider["groups"], provider["people"])
    grants = [(p["missing_permission"], p["where_to_grant"]) for p in parts if p["missing_permission"]]
    lines: list[str] = []
    for name, where in dict.fromkeys(grants):
        both = " (groups and people)" if grants.count((name, where)) > 1 else ""
        lines.append(f"  Grant {name}{both}: {where}")
    said = [part["provider_message"] for part in parts]
    words = f"  In {provider['label']}'s words"
    if said[0] and said[1] and said[0] != said[1]:
        lines += [f"{words} (groups): {said[0]}", f"{words} (people): {said[1]}"]
    elif said[0] and said[1]:
        lines.append(f"{words} (groups and people): {said[0]}")
    elif said[0] or said[1]:
        lines.append(f"{words}: {said[0] or said[1]}")
    return lines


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
    """Show per identity provider whether sync can read, its last sweep and counts.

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
        typer.echo(f"  Groups: {provider['groups']['summary']}")
        typer.echo(f"  People: {provider['people']['summary']}")
        for line in _part_lines(provider):
            typer.echo(line)
        typer.echo(f"  Last read: {provider['last_run_at'] or 'never'}")
        typer.echo(f"  Last sweep: {provider['last_sweep_at'] or 'never'} (every {provider['interval_minutes']} min)")
        counts = provider["counts"]
        typer.echo(
            f"  People {counts['people']}, owned {counts['owned']}, filled {counts['filled']}, "
            f"shadowed {counts['shadowed']}, stale {counts['stale']}, "
            f"leaving {counts['departures_pending']}, unmatched {counts['unmatched']}"
        )
        if provider["last_error"]:
            typer.echo(f"  Last error: {provider['last_error_message'] or provider['last_error']}")
    typer.echo("source: server")


@admin_directory_sync_app.command("run")
def run(
    provider: str | None = typer.Option(None, "--provider", help="entra, okta or google; every one when left out"),
    limit: int = typer.Option(100, "--limit", min=1, max=500, help="Ignored; a sweep reads everyone"),
    email: str | None = typer.Option(None, "--email", help="Re-read this one person now"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Sweep the identity providers now, or re-read one person."""
    if provider is not None and provider not in PROVIDERS:
        typer.echo(f"Error: --provider must be one of {', '.join(PROVIDERS)}.", err=True)
        raise typer.Exit(1)
    resp = api_post(f"{BASE}/run", json={"provider": provider, "limit": limit, "email": email}, timeout=240.0)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    for row in body["providers"]:
        if row["skipped"]:
            typer.echo(f"{row['provider']}: skipped. {row.get('message') or 'Not connected.'}")
            continue
        typer.echo(
            f"{row['provider']}: read {row['read']}, updated {row['updated']}, unchanged {row['unchanged']}, "
            f"gone {row['gone']}, failed {row['failed']}, blocked {row.get('blocked', 0)}"
        )
        if row["missing_scope"]:
            typer.echo(f"  Missing permission: {row['missing_scope']}")
        if row.get("message"):
            typer.echo(f"  {row['message']}")
    if body["timed_out"]:
        typer.echo("The run stopped at its time limit; the next scheduled sweep continues.")
