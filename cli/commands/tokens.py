"""`agnes auth token` — manage personal access tokens (#12)."""

import json as _json
import re
from datetime import UTC, datetime
from uuid import UUID

import typer

from cli.auth_errors import classify_401, emit, response_request
from cli.client import api_delete, api_get, api_post, error_detail, error_detail_object
from cli.lib.terminal_text import terminal_plain
from src.plain_text import to_plain_text

token_app = typer.Typer(help="Personal access tokens (long-lived CLI/CI auth)")
setup_bundle_app = typer.Typer(help="Manage your Cowork setup bundles.")
token_app.add_typer(setup_bundle_app, name="setup-bundle")


def _parse_ttl(ttl: str | None) -> int:
    """Parse "30d", "90d", "365d" → days."""
    m = re.fullmatch(r"(\d+)d", (ttl or "").lower().strip())
    if not m:
        raise typer.BadParameter(f"Invalid TTL: {ttl!r}. Use e.g. 30d, 90d or 365d; tokens expire within 365d.")
    return int(m.group(1))


def _status(row: dict) -> str:
    if row.get("revoked_at"):
        return "revoked"
    expires_at = row.get("expires_at")
    if not expires_at:
        return "active"
    try:
        expires = datetime.fromisoformat(expires_at)
    except ValueError:
        return "active"
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return "expired" if datetime.now(UTC) > expires else "active"


@token_app.command("create")
def create(
    name: str = typer.Option(..., "--name", help="Human label for the token"),
    ttl: str = typer.Option("90d", "--ttl", help="Lifetime, at most 365d (e.g. 30d, 90d, 365d)"),
    raw: bool = typer.Option(False, "--raw", help="Print only the raw token (for CI)"),
    surface: str = typer.Option(
        "all",
        "--surface",
        help=(
            "Data-read surface: 'all' (default — full catalog for admins, "
            "unchanged automation behavior) or 'stack' (catalog/query follow "
            "your stack even as admin; inert for non-admins)."
        ),
    ),
):
    """Create a new personal access token."""
    if surface not in ("all", "stack"):
        typer.echo("error: --surface must be 'all' or 'stack'", err=True)
        raise typer.Exit(1)
    body = {"name": name, "expires_in_days": _parse_ttl(ttl), "surface": surface}
    resp = api_post("/auth/tokens", json=body)
    if resp.status_code == 401:
        emit(classify_401({"detail": error_detail_object(resp)}, request=response_request(resp)), as_json=False)
    if resp.status_code != 201:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    data = resp.json()
    if raw:
        typer.echo(data["token"])
        return
    typer.echo("Personal access token created — this is shown ONCE:")
    typer.echo("")
    typer.echo(f"    {data['token']}")
    typer.echo("")
    typer.echo(f"id:      {data['id']}")
    typer.echo(f"name:    {data['name']}")
    typer.echo(f"expires: {data.get('expires_at') or 'never'}")
    typer.echo("")
    typer.echo("Export it so `agnes` can use it:")
    typer.echo(f"    export AGNES_TOKEN={data['token']}")


@token_app.command("list")
def list_tokens(as_json: bool = typer.Option(False, "--json")):
    """List your personal access tokens."""
    resp = api_get("/auth/tokens")
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    rows = resp.json()
    if as_json:
        typer.echo(_json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No tokens yet. Create one with: agnes auth token create --name <label>")
        return
    typer.echo(f"{'ID':36s} {'NAME':20s} {'PREFIX':10s} {'EXPIRES':20s} {'LAST USED':20s} STATUS")
    for r in rows:
        typer.echo(
            f"{r['id']:36s} {r['name']:20s} {r['prefix']:10s} "
            f"{(r.get('expires_at') or 'never'):20s} "
            f"{(r.get('last_used_at') or '-'):20s} {_status(r)}"
        )


@token_app.command("revoke")
def revoke(
    ident: str = typer.Argument(..., help="Token id, prefix, or name"),
):
    """Revoke a token."""
    resp = api_get("/auth/tokens")
    if resp.status_code != 200:
        typer.echo(f"Failed to list tokens: {resp.text}", err=True)
        raise typer.Exit(1)
    rows = resp.json()
    matches = [r for r in rows if r["id"] == ident] or [r for r in rows if r["prefix"] == ident or r["name"] == ident]
    live = [r for r in matches if not r.get("revoked_at")]
    if not live:
        if matches:
            typer.echo(f"Every token matching {ident} is already revoked; nothing to revoke.", err=True)
        else:
            typer.echo(f"No token matches {ident}", err=True)
        raise typer.Exit(1)
    if len(live) > 1:
        typer.echo(f"{len(live)} tokens that are not revoked match {ident}; revoke one by its id:", err=True)
        for r in live:
            typer.echo(
                f"  {r['id']}  {r['name']}  {r['prefix']}  created {r.get('created_at') or '-'}  {_status(r)}",
                err=True,
            )
        raise typer.Exit(1)
    match = live[0]
    del_resp = api_delete(f"/auth/tokens/{match['id']}")
    if del_resp.status_code != 204:
        typer.echo(f"Failed: {del_resp.text}", err=True)
        raise typer.Exit(1)
    typer.echo(f"Revoked token {match['id']} ({match['name']})")


def _setup_bundle_terminal_line(value: str) -> str:
    return to_plain_text(terminal_plain(value))


@setup_bundle_app.command("list")
def list_setup_bundles(as_json: bool = typer.Option(False, "--json", help="Print JSON")):
    """List your Cowork setup bundles that can still be exchanged.

    This reads only from the server, which tracks whether a bundle can still be exchanged.
    """
    resp = api_get("/api/user/setup-tokens")
    if resp.status_code != 200:
        typer.echo(f"Could not list Cowork setup bundles: {_setup_bundle_terminal_line(error_detail(resp))}", err=True)
        raise typer.Exit(1)
    rows = resp.json()
    if as_json:
        typer.echo(_json.dumps({"data": rows, "origin": "server"}, indent=2))
        return
    if rows:
        typer.echo(f"{'ID':36s}  {'CREATED':32s}  EXPIRES")
        for bundle in rows:
            ident, created, expires = (
                _setup_bundle_terminal_line(bundle[key]) for key in ("id", "created_at", "expires_at")
            )
            typer.echo(f"{ident:36s}  {created:32s}  {expires}")
    else:
        typer.echo("No Cowork setup bundles are waiting to be exchanged.")
    typer.echo("source: server")


@setup_bundle_app.command("revoke")
def revoke_setup_bundle(bundle_id: UUID = typer.Argument(..., help="Full bundle ID from setup-bundle list")):
    """Revoke a Cowork setup bundle before it is exchanged.

    This also revokes the access token included in the bundle.
    """
    resp = api_delete(f"/api/user/setup-tokens/{bundle_id}")
    token_hint = (
        "If this bundle was already exchanged, use `agnes auth token list` to find and revoke "
        f"the Agnes Cowork (bundle {bundle_id.hex[:8]}) token."
    )
    if resp.status_code == 404:
        typer.echo("Bundle not found. Run `agnes auth token setup-bundle list` to see active bundles.", err=True)
        typer.echo(token_hint, err=True)
        raise typer.Exit(1)
    if resp.status_code != 204:
        typer.echo(
            f"Could not revoke the Cowork setup bundle: {_setup_bundle_terminal_line(error_detail(resp))}", err=True
        )
        raise typer.Exit(1)
    typer.echo(f"Revoked Cowork setup bundle {bundle_id}")
    typer.echo(token_hint)
