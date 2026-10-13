from __future__ import annotations

import json
from typing import Any

import typer

from cli.client import api_get, api_post

access_app = typer.Typer(help="Document permissions: permission walks, membership snapshots, consent check")


def _path(connection_id: str, suffix: str = "") -> str:
    return f"/api/admin/sharepoint/connections/{connection_id}/access{suffix}"


def _body_or_exit(resp: Any, ok: tuple[int, ...] = (200, 202)) -> dict[str, Any]:
    if resp.status_code not in ok:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        typer.echo(f"Error {resp.status_code}: {detail}", err=True)
        raise typer.Exit(1)
    body: dict[str, Any] = resp.json()
    return body


@access_app.command("status")
def access_status(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Permission walk, ACL Sets, ignored entries, redeemed links, membership snapshots and readiness of one
    SharePoint connection."""
    body = _body_or_exit(api_get(_path(connection_id)))
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    for drive in body.get("drives") or []:
        sets = drive.get("acl_sets") or {}
        stats = drive.get("walk_stats") or {}
        typer.echo(
            f"drive {drive['drive_id']}: walk {drive['delta_status']} (last {drive.get('delta_synced_at') or 'never'}, "
            f"{'ready' if drive.get('fresh') else 'not ready'}) · ACL Sets ok {sets.get('ok', 0)}, "
            f"partial {sets.get('partial', 0)} · files bound {drive['bindings'].get('verified', 0)}, "
            f"unverified {drive['bindings'].get('unverified', 0)} · {stats.get('seconds', '-')} s"
        )
        if drive.get("walk_error"):
            typer.echo(f"  last error: {drive['walk_error']}")
    for scope in body.get("not_walked_scopes") or []:
        typer.echo(f"{scope['kind']} {scope['id']}: never walked (not ready)")
    entries = body.get("entries") or {}
    typer.echo(
        f"ignored permission entries: {entries.get('ignored_total', 0)} "
        f"{json.dumps(entries.get('ignored_entries') or {})}, hidden-membership groups "
        f"{entries.get('hidden_membership_entries', 0)}"
    )
    typer.echo(
        f"redeemed organization links: {entries.get('redeemed_link_items', 0)} item(s), "
        f"{entries.get('redeemed_link_files', 0)} bound document(s), "
        f"{entries.get('redeemed_link_redeemers', 0)} redeemer(s)"
    )
    typer.echo(f"site groups: {json.dumps(body.get('site_groups') or {})}")
    typer.echo(f"membership snapshots: {json.dumps(body.get('membership_snapshots') or {})}")
    typer.echo(f"readiness: {json.dumps(body.get('readiness') or {})}")


@access_app.command("walk")
def access_walk(connection_id: str = typer.Argument(..., help="SharePoint source_connections id")):
    """Start a permission walk of every drive the connection's scopes cover."""
    body = _body_or_exit(api_post(_path(connection_id, "/walk")))
    for job in body.get("jobs") or []:
        typer.echo(f"drive {job['drive_id']}: job {job['job_id']}{' (already queued)' if job['deduped'] else ''}")
    for site in body.get("sites_without_drives") or []:
        typer.echo(f"site {site}: no document library visible (is the site granted to the app?)")


@access_app.command("membership-refresh")
def access_membership_refresh(connection_id: str = typer.Argument(..., help="SharePoint source_connections id")):
    """Refresh site-group and user membership snapshots now, once."""
    body = _body_or_exit(api_post(_path(connection_id, "/membership-refresh")))
    typer.echo(f"job {body.get('job_id')}{' (already queued)' if body.get('deduped') else ''}")


@access_app.command("consent-check")
def access_consent_check(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Read-only check of the Graph and SharePoint REST permissions the document model needs."""
    body = _body_or_exit(api_post(_path(connection_id, "/consent-check")))
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    for check in body.get("checks") or []:
        state = {True: "ok", False: "FAILED", None: "skipped"}[check.get("ok")]
        detail = f" ({check['detail']})" if check.get("detail") else ""
        typer.echo(f"{check['check']}: {state}{detail}")
