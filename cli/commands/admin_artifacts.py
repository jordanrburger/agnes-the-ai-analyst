"""`agnes admin artifacts …` — usage, ownership transfer, GC trigger, and the
service-account live-data audience (wave 2 Task 7).

Thin wrappers over `app/api/publications_admin.py` (usage, transfer-ownership),
`app/api/publications_gc.py` (gc), and
`app/api/admin_service_accounts.py::set_service_account_artifact_audience`
(audience) — `require_admin` on every route.
"""

from __future__ import annotations

import json

import typer

from cli.client import api_get, api_post, api_put

admin_artifacts_app = typer.Typer(help="Admin: Artifacts usage, ownership, GC", no_args_is_help=True)

_BASE = "/api/admin/artifacts"


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 — error rendering must never itself crash
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("error") or f"HTTP {resp.status_code}"
        typer.echo(f"Error: {message} (HTTP {resp.status_code})", err=True)
        hint = detail.get("hint")
        if hint:
            typer.echo(f"  hint: {hint}", err=True)
    elif isinstance(detail, str) and detail:
        typer.echo(f"Error: {detail} (HTTP {resp.status_code})", err=True)
    elif isinstance(body, dict) and body.get("error"):
        typer.echo(f"Error: {body['error']} (HTTP {resp.status_code})", err=True)
    else:
        typer.echo(f"Error (HTTP {resp.status_code}): {resp.text or ''}", err=True)
    raise typer.Exit(1)


@admin_artifacts_app.command("usage")
def usage(as_json: bool = typer.Option(False, "--json")):
    """Stored bytes and version counts per owner and for the instance."""
    resp = api_get(f"{_BASE}/usage")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"bucket={body.get('bucket')}")
    instance = body.get("instance") or {}
    typer.echo(
        f"instance: {instance.get('publications', 0)} publications, "
        f"{instance.get('versions', 0)} versions, {instance.get('bytes', 0)} bytes"
    )
    typer.echo(f"{'OWNER':<28}{'PUBLICATIONS':<14}{'VERSIONS':<10}BYTES")
    for owner in body.get("owners") or []:
        typer.echo(
            f"{owner.get('owner_user_id', ''):<28}{owner.get('publications', 0):<14}"
            f"{owner.get('versions', 0):<10}{owner.get('bytes', 0)}"
        )


@admin_artifacts_app.command("transfer")
def transfer(
    publication_id: str = typer.Argument(...),
    to: str = typer.Option(..., "--to", help="New owner user id"),
):
    """Transfer ownership of a publication to another user."""
    resp = api_post(f"{_BASE}/{publication_id}/transfer-ownership", json={"new_owner_user_id": to})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"{publication_id} now owned by {to}")


@admin_artifacts_app.command("audience")
def audience(
    service_account_id: str = typer.Argument(...),
    groups: str | None = typer.Option(None, "--groups", help="Comma-separated group ids this account may serve"),
    clear: bool = typer.Option(False, "--clear", help="Clear the audience — the account backs no shared artifact"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show, set or clear the groups a service account may serve artifact
    live data to (spec §2.1) — `GET`/`PUT /api/admin/service-accounts/{id}/artifact-audience`.

    With neither --groups nor --clear it shows the current audience."""
    path = f"/api/admin/service-accounts/{service_account_id}/artifact-audience"
    if groups is None and not clear:
        resp = api_get(path)
    else:
        if groups is not None and clear:
            typer.echo("Pass only one of --groups or --clear.", err=True)
            raise typer.Exit(2)
        group_ids = None if clear else [g.strip() for g in (groups or "").split(",") if g.strip()]
        resp = api_put(path, json={"group_ids": group_ids})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"service_account_id={row.get('service_account_id')} group_ids={row.get('group_ids')}")


@admin_artifacts_app.command("gc")
def gc():
    """Trigger the publications garbage-collection sweep (blob-delete, reserved-expire, reconcile)."""
    resp = api_post(f"{_BASE}/gc")
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if body.get("status") == "skipped":
        typer.echo(f"skipped: {body.get('reason')}")
        return
    typer.echo(f"queued: {body.get('jobs')}")


__all__ = ["admin_artifacts_app"]
