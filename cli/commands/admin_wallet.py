from __future__ import annotations

import json

import typer
from eth_account import Account

from cli.client import api_delete, api_get, api_put, error_detail

admin_wallet_app = typer.Typer(
    help="Admin: the Agent Wallet operating key and chain RPC URL (write-only)", no_args_is_help=True
)
admin_wallet_key_app = typer.Typer(help="The wallet's operating private key", no_args_is_help=True)
admin_wallet_rpc_app = typer.Typer(help="The chain RPC URL", no_args_is_help=True)
admin_wallet_app.add_typer(admin_wallet_key_app, name="key")
admin_wallet_allowance_app = typer.Typer(help="Per-user Spending Allowances", no_args_is_help=True)
admin_wallet_app.add_typer(admin_wallet_rpc_app, name="rpc")
admin_wallet_app.add_typer(admin_wallet_allowance_app, name="allowance")

_API = "/api/admin/wallet"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _upload_key(private_key: str) -> dict:
    resp = api_put(f"{_API}/key", json={"private_key": private_key})
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


@admin_wallet_key_app.command("set")
def key_set():
    """Store the operating key (hidden prompt, never on argv) and activate its wallet."""
    private_key = typer.prompt("Operating private key", hide_input=True)
    body = _upload_key(private_key)
    typer.echo(f"Operating key stored (encrypted in the server vault). Wallet {body['address']} on {body['network']}.")


@admin_wallet_key_app.command("generate")
def key_generate():
    """Generate a fresh operating key locally, show it once, and upload it."""
    account = Account.create()
    private_key = "0x" + account.key.hex().removeprefix("0x")
    typer.echo(f"Address:     {account.address}")
    typer.echo(f"Private key: {private_key}")
    typer.echo("Back this key up now. It is shown once and the server never returns it.")
    body = _upload_key(private_key)
    typer.echo(f"Uploaded. Fund {body['address']} with testnet USDC on {body['network']}.")


@admin_wallet_key_app.command("delete")
def key_delete(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt")):
    """Retire the active wallet and delete the operating key from the vault."""
    if not yes:
        typer.confirm("Retire the wallet and delete its key? No new payments can be signed.", abort=True)
    resp = api_delete(f"{_API}/key")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo("Wallet retired and operating key deleted.")


@admin_wallet_rpc_app.command("set")
def rpc_set():
    """Store the chain RPC URL (hidden prompt; it usually embeds a provider key)."""
    url = typer.prompt("Chain RPC URL", hide_input=True)
    resp = api_put(f"{_API}/rpc-url", json={"url": url})
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo("Chain RPC URL stored (encrypted in the server vault).")


@admin_wallet_app.command("secrets")
def secrets(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Whether the key and RPC URL are set, and the active wallet address. Never a value."""
    resp = api_get(f"{_API}/secrets")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"key: {'set' if body['key'] else 'unset'}")
    typer.echo(f"rpc_url: {'set' if body['rpc_url'] else 'unset'}")
    typer.echo(f"address: {body['address'] or '-'}")


@admin_wallet_allowance_app.command("set")
def allowance_set(
    user_id: str = typer.Argument(..., help="User id"),
    daily: str = typer.Option(..., "--daily", help="Daily USD ceiling, e.g. 2 or 0.5"),
    monthly: str = typer.Option(..., "--monthly", help="Monthly USD ceiling"),
    frozen: bool = typer.Option(False, "--frozen", help="Freeze the user's spending"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Set a user's Spending Allowance (needs your interactive login or own full-surface PAT)."""
    resp = api_put(
        f"/api/v1/wallet/allowances/{user_id}", json={"daily_usd": daily, "monthly_usd": monthly, "frozen": frozen}
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(_allowance_line(body))


@admin_wallet_allowance_app.command("list")
def allowance_list(
    limit: int = typer.Option(100, "--limit", min=1, help="Maximum rows"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List every user's Spending Allowance."""
    resp = api_get("/api/v1/wallet/allowances")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()[:limit]
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No allowances.")
        return
    for row in rows:
        typer.echo(_allowance_line(row))


def _allowance_line(row: dict) -> str:
    state = "frozen" if row["frozen"] else "active"
    return f"{row['user_id']}  daily=${row['daily_usd']}  monthly=${row['monthly_usd']}  {state}"
