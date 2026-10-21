"""`agnes admin marketplace` — curated-marketplace admin operations.

CLI counterpart to the ``/api/marketplaces`` admin surface.

Plugins are addressed as one positional ``<marketplace>/<plugin>`` ref — the
same shape ``resource_grants.resource_id`` uses, so the ref an admin sees in
grant listings pastes straight into these commands.
"""

from __future__ import annotations

import json
from typing import Tuple
from urllib.parse import quote

import typer

from cli.client import api_get, api_patch, api_post

admin_marketplace_app = typer.Typer(help="Admin: curated marketplace operations")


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
    if resp.status_code == 404:
        typer.echo("Hint: `agnes admin marketplace list` shows registered marketplace slugs.", err=True)
    raise typer.Exit(1)


def _split_plugin_ref(ref: str) -> Tuple[str, str]:
    """Split ``<marketplace>/<plugin>`` — the grant resource_id shape."""
    marketplace, sep, plugin = ref.partition("/")
    if not sep or not marketplace.strip() or not plugin.strip():
        typer.echo(
            f"Error: expected <marketplace>/<plugin> (e.g. my-kit/my-plugin), got {ref!r}.",
            err=True,
        )
        typer.echo("Hint: `agnes admin marketplace list` shows registered marketplace slugs.", err=True)
        raise typer.Exit(1)
    return marketplace.strip(), plugin.strip()


def _plugin_action_path(marketplace: str, plugin: str, action: str) -> str:
    return f"/api/marketplaces/{quote(marketplace, safe='')}/plugins/{quote(plugin, safe='')}/{action}"


@admin_marketplace_app.command("list")
def list_marketplaces(
    as_json: bool = typer.Option(False, "--json"),
):
    """List registered curated marketplaces."""
    resp = api_get("/api/marketplaces")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No marketplaces registered.")
        return
    slug_w = max(len("SLUG"), max(len(r.get("id", "")) for r in rows))
    name_w = max(len("NAME"), max(len(r.get("name", "") or "") for r in rows))
    typer.echo(f"{'SLUG':<{slug_w}}  {'NAME':<{name_w}}  {'PLUGINS':>7}  {'LAST SYNC':<20}  {'COMMIT':<8} TOKEN")
    for r in rows:
        synced = (r.get("last_synced_at") or "never")[:19]
        sha = (r.get("last_commit_sha") or "")[:7] or "—"
        typer.echo(
            f"{r.get('id', ''):<{slug_w}}  {(r.get('name') or ''):<{name_w}}  "
            f"{r.get('plugin_count', 0):>7}  {synced:<20}  {sha:<8} {_token_summary(r)}"
        )
        if r.get("manifest_dir"):
            typer.echo(f"{'':<{slug_w}}  manifest dir: {r['manifest_dir']}")
        if r.get("last_error"):
            typer.echo(f"{'':<{slug_w}}  last error: {r['last_error']}")
        warning = _token_warning_line(r)
        if warning:
            typer.echo(f"{'':<{slug_w}}  token: {warning}")


def _token_summary(r: dict) -> str:
    if not r.get("has_token"):
        return "—"
    status = r.get("token_expiry_status")
    if status == "expired":
        return "EXPIRED"
    if status == "expiring":
        return f"expires in {r.get('token_expires_in_days')}d"
    if status == "ok":
        return f"expires {(r.get('token_expires_at') or '')[:10]}"
    return "set"


def _token_warning_line(r: dict) -> str | None:
    if not r.get("has_token"):
        return None
    who = f" (set by {r['token_set_by']} on {(r.get('token_set_at') or '')[:10]})" if r.get("token_set_by") else ""
    status = r.get("token_expiry_status")
    if status == "expired":
        return f"expired on {(r.get('token_expires_at') or '')[:10]}{who} — rotate it before the next sync"
    if status == "expiring":
        return f"expires in {r.get('token_expires_in_days')} day(s){who} — rotate it before then"
    if status is None:
        return f"expiry not recorded{who} — `agnes admin marketplace set-token {r.get('id')} --expires-at YYYY-MM-DD --keep-token`"
    return None


@admin_marketplace_app.command("set-token")
def set_token(
    slug: str = typer.Argument(..., help="Marketplace slug (see `agnes admin marketplace list`)"),
    expires_at: str | None = typer.Option(
        None,
        "--expires-at",
        help="When the credential expires (YYYY-MM-DD, taken as the start of that day in UTC, or an ISO 8601 timestamp); Agnes warns 7 days before.",
    ),
    keep_token: bool = typer.Option(
        False,
        "--keep-token",
        help="Only record --expires-at for the token already stored; do not prompt for a new one.",
    ),
    clear: bool = typer.Option(False, "--clear", help="Remove the stored token (the marketplace becomes public)."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Rotate a marketplace's git token and record when it expires.

    The token is read from a hidden prompt, never from an argument, and is
    stored in the instance vault; the expiry is what the admin page, this
    list and the nightly sync warn from.
    """
    if clear and (expires_at or keep_token):
        typer.echo("Error: --clear cannot be combined with --expires-at or --keep-token.", err=True)
        raise typer.Exit(1)
    payload: dict = {}
    if clear:
        payload["token"] = ""
    elif keep_token:
        if not expires_at:
            typer.echo("Error: --keep-token needs --expires-at.", err=True)
            raise typer.Exit(1)
        payload["token_expires_at"] = expires_at
    else:
        token = typer.prompt("Access token", hide_input=True).strip()
        if not token:
            typer.echo("Error: an empty token was entered; use --clear to remove the stored one.", err=True)
            raise typer.Exit(1)
        payload["token"] = token
        payload["token_expires_at"] = expires_at or None
    resp = api_patch(f"/api/marketplaces/{quote(slug, safe='')}", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    if clear:
        typer.echo(f"Cleared the token for {slug}")
        return
    typer.echo(f"Token for {slug}: {_token_summary(result)}")
    warning = _token_warning_line(result)
    if warning:
        typer.echo(f"token: {warning}")


@admin_marketplace_app.command("set-manifest-dir")
def set_manifest_dir(
    slug: str = typer.Argument(..., help="Marketplace slug (see `agnes admin marketplace list`)"),
    manifest_dir: str | None = typer.Argument(
        None,
        help="Folder of the repository whose .claude-plugin/marketplace.json Agnes reads, e.g. agnes.",
    ),
    clear: bool = typer.Option(False, "--clear", help="Read the manifest at the repository root again."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Read a marketplace's manifest from a folder of its repository instead of the root.

    Plugin sources in that manifest resolve from that folder, as Claude Code
    resolves them. Takes effect at the next sync (`agnes admin marketplace sync`).
    Needs the `marketplace_manifest_dir` switch.
    """
    if clear == bool(manifest_dir):
        typer.echo("Error: give either a folder or --clear.", err=True)
        raise typer.Exit(1)
    resp = api_patch(f"/api/marketplaces/{quote(slug, safe='')}", json={"manifest_dir": "" if clear else manifest_dir})
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    where = result.get("manifest_dir") or "the repository root"
    typer.echo(f"{slug} reads its manifest from {where} at the next sync")


@admin_marketplace_app.command("sync")
def sync_marketplace(
    slug: str = typer.Argument(..., help="Marketplace slug (see `agnes admin marketplace list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Clone/refresh one marketplace now (instead of waiting for the nightly sync)."""
    resp = api_post(f"/api/marketplaces/{quote(slug, safe='')}/sync", timeout=300.0)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    commit = (result.get("commit") or "")[:7] or "—"
    typer.echo(f"Synced {slug}: {result.get('action', 'ok')} @ {commit}, {result.get('plugin_count', 0)} plugin(s)")


@admin_marketplace_app.command("disable-plugin")
def disable_plugin(
    plugin_ref: str = typer.Argument(..., help="<marketplace>/<plugin>, e.g. my-kit/my-plugin"),
    revoke_grants: bool = typer.Option(
        False,
        "--revoke-grants",
        help="Also delete every group grant on the plugin (permanent retirement).",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Admin-disable a plugin instance-wide (drops out of every served surface).

    Plain disable keeps grants, so `enable-plugin` later restores the plugin
    for the same groups. With --revoke-grants the grants are deleted in the
    same call — the one-action retirement for a deprecated plugin.
    """
    marketplace, plugin = _split_plugin_ref(plugin_ref)
    kwargs = {"json": {"revoke_grants": True}} if revoke_grants else {}
    resp = api_post(_plugin_action_path(marketplace, plugin, "disable"), **kwargs)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    revoked = result.get("revoked_grants", 0)
    suffix = f" — revoked {revoked} grant(s)" if revoked else ""
    typer.echo(f"Disabled {marketplace}/{plugin}{suffix}")


@admin_marketplace_app.command("enable-plugin")
def enable_plugin(
    plugin_ref: str = typer.Argument(..., help="<marketplace>/<plugin>, e.g. my-kit/my-plugin"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Re-enable a previously disabled plugin (for callers still holding a grant).

    Note: a plugin whose upstream marketplace-metadata.json marks it
    ``deprecated`` is re-disabled automatically on the next sync.
    """
    marketplace, plugin = _split_plugin_ref(plugin_ref)
    resp = api_post(_plugin_action_path(marketplace, plugin, "enable"))
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"Enabled {marketplace}/{plugin}")
