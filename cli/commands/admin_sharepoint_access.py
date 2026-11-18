from __future__ import annotations

import json
from typing import Any

import typer

from cli.client import api_delete, api_get, api_post

access_app = typer.Typer(help="Inspect and refresh document permissions of a SharePoint connection.")


webhook_secret_app = typer.Typer(help="Manage the change-notification secret of a SharePoint connection.")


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
    """Show the permission state and readiness of one SharePoint connection.

    Permission walk, ACL Sets, ignored entries, redeemed links, membership snapshots and readiness of one
    SharePoint connection."""
    body = _body_or_exit(api_get(_path(connection_id)))
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    for drive in body.get("drives") or []:
        sets = drive.get("acl_sets") or {}
        stats = drive.get("walk_stats") or {}
        typer.echo(
            f"drive {drive['drive_id']}: walk {drive['walk_state']} (last {drive.get('delta_synced_at') or 'never'}, "
            f"{'ready' if drive.get('fresh') else 'not ready'}) · ACL Sets ok {sets.get('ok', 0)}, "
            f"partial {sets.get('partial', 0)} · files bound {drive['bindings'].get('verified', 0)}, "
            f"unverified {drive['bindings'].get('unverified', 0)} · {stats.get('seconds', '-')} s"
        )
        if drive.get("managed"):
            typer.echo(
                f"  generation requested {drive.get('requested_gen')}, permissions {drive.get('completed_gen')}, "
                f"content {drive.get('content_completed_gen')} · permissions read {drive.get('acl_read_at') or 'never'}, "
                f"content synced {drive.get('content_synced_at') or 'never'}, "
                f"content read {drive.get('content_read_at') or 'never'} · "
                f"permission gap since {drive.get('acl_gap_since') or 'none'}, "
                f"reconciled {drive.get('reconciled_at') or 'never'}"
            )
        full = drive.get("last_full_refresh")
        if full:
            typer.echo(
                f"  last full permission refresh {full['finished_at']}: {full['path_sets']} sets on the path of "
                f"served files read in {full['path_seconds']} s, {full['permission_reads']} reads in total"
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
    tracking = body.get("membership_change_tracking")
    if tracking:
        typer.echo(
            f"membership change tracking: {tracking['state']}, last read {tracking.get('last_ok_at') or 'never'}"
        )
        subscriptions = tracking.get("subscriptions") or []
        if subscriptions:
            for subscription in subscriptions:
                typer.echo(
                    f"  change notifications on {subscription['resource']} until {subscription.get('expires_at')}"
                )
        else:
            typer.echo("  no change notifications, read every 5 minutes")
        for resource in tracking.get("resources") or []:
            if resource["state"] == "off":
                typer.echo(
                    f"  {resource['resource']}: no consent, next try after {resource.get('consent_denied_until')}"
                    f" ({resource.get('last_error') or ''})"
                )
    typer.echo(f"readiness: {json.dumps(body.get('readiness') or {})}")


@access_app.command("walk")
def access_walk(connection_id: str = typer.Argument(..., help="SharePoint source_connections id")):
    """Start a permission walk of every drive the connection's scopes cover."""
    body = _body_or_exit(api_post(_path(connection_id, "/walk")))
    for job in body.get("jobs") or []:
        typer.echo(f"drive {job['drive_id']}: job {job['job_id']}{' (already queued)' if job['deduped'] else ''}")
    for site in body.get("sites_without_drives") or []:
        typer.echo(f"site {site}: no document library visible (is the site granted to the app?)")


def scope_load(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    scope_id: str = typer.Argument(..., help="source_scope_id of a folder or drive scope"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Load a scope on a never-walked library without crawling the connection.

    Starts a permission walk of the scope's drive alone. When it finishes, the content delta lists that drive
    once and ingests what the connection's scopes on it cover; other drives keep syncing meanwhile. Watch it with
    `agnes admin sharepoint access status` and `agnes admin sharepoint runs`. A drive that is already walked is
    reported and left alone. Needs document mode."""
    body = _body_or_exit(
        api_post(f"/api/admin/sharepoint/connections/{connection_id}/scopes/load", json={"scope_id": scope_id})
    )
    if as_json:
        typer.echo(json.dumps(body))
        return
    if body["status"] == "drive_already_managed":
        typer.echo(f"drive {body['drive_id']} is already walked; nothing started")
        return
    typer.echo(f"drive {body['drive_id']}: job {body['job_id']}{' (already queued)' if body['deduped'] else ''}")


@access_app.command("membership-refresh")
def access_membership_refresh(
    connection_id: str | None = typer.Argument(None, help="SharePoint source_connections id"),
    user_id: str | None = typer.Option(None, "--user", help="Agnes user id: refresh only this user's snapshot"),
):
    """Refresh membership snapshots for a connection's tenant or one user.

    Refresh membership snapshots now: every linked user of the connection's tenant and its site groups, or
    with --user one user in every SharePoint connection of that user's tenant."""
    if (connection_id is None) == (user_id is None):
        typer.echo("Give either a connection id or --user <user id>.", err=True)
        raise typer.Exit(2)
    if user_id is not None:
        body = _body_or_exit(api_post(f"/api/admin/sharepoint/users/{user_id}/membership-refresh"))
        for job in body.get("jobs") or []:
            typer.echo(
                f"connection {job['connection_id']}: job {job['job_id']}{' (already queued)' if job['deduped'] else ''}"
            )
        return
    body = _body_or_exit(api_post(_path(str(connection_id), "/membership-refresh")))
    typer.echo(f"job {body.get('job_id')}{' (already queued)' if body.get('deduped') else ''}")


@access_app.command("acl-refresh")
def access_acl_refresh(connection_id: str = typer.Argument(..., help="SharePoint source_connections id")):
    """Re-read the permissions of every ACL Set of every managed drive now."""
    body = _body_or_exit(api_post(_path(connection_id, "/acl-refresh")))
    for job in body.get("jobs") or []:
        typer.echo(f"drive {job['drive_id']}: job {job['job_id']}{' (already queued)' if job['deduped'] else ''}")
    if not body.get("jobs"):
        typer.echo("no managed drive: run `agnes admin sharepoint access walk` first")


@access_app.command("consent-check")
def access_consent_check(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Check the Graph and SharePoint permissions the document model needs.

    Read-only check of the Graph and SharePoint REST permissions the document model needs.
    """
    body = _body_or_exit(api_post(_path(connection_id, "/consent-check")))
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    for check in body.get("checks") or []:
        state = {True: "ok", False: "FAILED", None: "skipped"}[check.get("ok")]
        detail = f" ({check['detail']})" if check.get("detail") else ""
        typer.echo(f"{check['check']}: {state}{detail}")


def _secret_path(connection_id: str) -> str:
    return f"/api/admin/sharepoint/connections/{connection_id}/webhook/secret"


@webhook_secret_app.command("status")
def webhook_secret_status(connection_id: str = typer.Argument(..., help="SharePoint source_connections id")):
    """Show whether the connection has a webhook secret and whether it is in the vault."""
    body = _body_or_exit(api_get(_secret_path(connection_id)))
    typer.echo(f"secret set: {body['has_secret']}, in vault: {body['in_vault']}")


@webhook_secret_app.command("rotate")
def webhook_secret_rotate(connection_id: str = typer.Argument(..., help="SharePoint source_connections id")):
    """Generate a new webhook secret.

    A walked connection keeps it in the vault and it is not shown.
    """
    body = _body_or_exit(api_post(f"/api/admin/sharepoint/connections/{connection_id}/webhook"))
    typer.echo(f"webhook url: {body['webhook_url']}")
    if body.get("secret"):
        typer.echo(f"secret: {body['secret']}")
    else:
        typer.echo("secret stored in the vault; run subscriptions ensure to apply it")


@webhook_secret_app.command("delete")
def webhook_secret_delete(connection_id: str = typer.Argument(..., help="SharePoint source_connections id")):
    """Delete the connection's webhook secret."""
    _body_or_exit_empty(api_delete(_secret_path(connection_id)))
    typer.echo("deleted")


def _body_or_exit_empty(resp: Any) -> None:
    if resp.status_code != 204:
        _body_or_exit(resp, ok=())
