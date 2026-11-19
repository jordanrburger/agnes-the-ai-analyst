"""`agnes auth token` — manage personal access tokens (#12)."""

import json as _json
import re
from datetime import UTC, datetime

import typer

from cli.auth_errors import classify_401, emit, response_request
from cli.client import api_delete, api_get, api_post, error_detail, error_detail_object

token_app = typer.Typer(help="Personal access tokens (long-lived CLI/CI auth)")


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
    matches = [r for r in rows if r["id"] == ident or r["prefix"] == ident or r["name"] == ident]
    live = [r for r in matches if not r.get("revoked_at")]
    by_id = [r for r in live if r["id"] == ident]
    if by_id:
        live = by_id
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
