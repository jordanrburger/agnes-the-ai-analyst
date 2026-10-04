from __future__ import annotations

import json
from secrets import token_bytes
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put, error_detail

admin_wallet_app = typer.Typer(
    help="Admin: the Agent Wallet operating key and chain RPC URL (write-only)", no_args_is_help=True
)
admin_wallet_key_app = typer.Typer(help="The wallet's operating private key", no_args_is_help=True)
admin_wallet_rpc_app = typer.Typer(help="The chain RPC URL", no_args_is_help=True)
admin_wallet_app.add_typer(admin_wallet_key_app, name="key")
admin_wallet_allowance_app = typer.Typer(help="Per-user Spending Allowances", no_args_is_help=True)
admin_wallet_app.add_typer(admin_wallet_rpc_app, name="rpc")
admin_wallet_app.add_typer(admin_wallet_allowance_app, name="allowance")
admin_wallet_merchant_app = typer.Typer(help="Block, promote or reset a Merchant", no_args_is_help=True)
admin_wallet_app.add_typer(admin_wallet_merchant_app, name="merchant")

_API = "/api/admin/wallet"
_SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_FINANCE = "/api/v1/wallet"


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
    private_key = _generate_private_key()
    body = _upload_key(private_key)
    typer.echo(f"Address:     {body['address']}")
    typer.echo(f"Private key: {private_key}")
    typer.echo("Back this key up now. It is shown once and the server never returns it.")
    funding = "real USDC on base (mainnet)" if body["network"] == "base" else f"testnet USDC on {body['network']}"
    typer.echo(f"Uploaded. Fund {body['address']} with {funding}.")


def _generate_private_key() -> str:
    while True:
        scalar = int.from_bytes(token_bytes(32), "big")
        if 0 < scalar < _SECP256K1_ORDER:
            return "0x" + scalar.to_bytes(32, "big").hex()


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
def rpc_set(
    network: str | None = typer.Option(
        None, "--network", help="base or base-sepolia; defaults to the configured wallet.network"
    ),
):
    """Store a network's chain RPC URL (hidden prompt; it usually embeds a provider key)."""
    url = typer.prompt("Chain RPC URL", hide_input=True)
    payload = {"url": url} if network is None else {"url": url, "network": network}
    resp = api_put(f"{_API}/rpc-url", json=payload)
    if resp.status_code not in (200, 204):
        _fail(resp)
    target = network or "the configured network"
    typer.echo(f"Chain RPC URL for {target} stored (encrypted in the server vault).")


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
    if "rpc_urls" in body:
        for name, present in body["rpc_urls"].items():
            typer.echo(f"rpc_url {name}: {'set' if present else 'unset'}")
    else:
        typer.echo(f"rpc_url: {'set' if body['rpc_url'] else 'unset'}")
    typer.echo(f"address: {body['address'] or '-'}")


@admin_wallet_allowance_app.command("set")
def allowance_set(
    user: str = typer.Argument(..., help="User id or email"),
    daily: str = typer.Option(..., "--daily", help="Daily USD ceiling, e.g. 2 or 0.5"),
    monthly: str = typer.Option(..., "--monthly", help="Monthly USD ceiling"),
    frozen: bool = typer.Option(False, "--frozen", help="Freeze the user's spending"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Set a user's Spending Allowance (needs your interactive login or own full-surface PAT)."""
    resp = api_put(
        f"/api/v1/wallet/allowances/{quote(user, safe='@')}", json={"daily_usd": daily, "monthly_usd": monthly, "frozen": frozen}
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
    who = row.get("email") or row["user_id"]
    return f"{who}  daily=${row['daily_usd']}  monthly=${row['monthly_usd']}  {state}"


def _usd(value: str | None) -> str:
    return "-" if value is None else f"${value}"


@admin_wallet_app.command("overview")
def overview(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Wallet address, status, on-chain balance, outstanding and settled spend."""
    resp = api_get(f"{_FINANCE}/overview")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    balance = _usd(body["balance_usd"]) if body["balance_usd"] is not None else f"unavailable ({body['balance_error']})"
    typer.echo(f"wallet: {body['address']} on {body['network']} ({body['status']})")
    typer.echo(f"balance: {balance}")
    typer.echo(f"outstanding: ${body['outstanding_usd']} ({body['signed_count']} signed)")
    typer.echo(f"settled today: ${body['settled_today_usd']}  this month: ${body['settled_month_usd']}")
    typer.echo(f"scan cursor block: {body['scan_cursor_block']}")
    if body["scan_halted_reason"]:
        typer.echo(f"scan halted: {body['scan_halted_reason']}")


@admin_wallet_app.command("purchases")
def purchases(
    user: str | None = typer.Option(None, "--user", help="Funding User id"),
    agent: str | None = typer.Option(None, "--agent", help="Agent id"),
    merchant: str | None = typer.Option(None, "--merchant", help="Merchant id"),
    mandate: str | None = typer.Option(None, "--mandate", help="Spending Mandate id"),
    state: str | None = typer.Option(None, "--state", help="reserved, signed, settled, released or refused"),
    since: str | None = typer.Option(None, "--since", help="ISO-8601 timestamp"),
    until: str | None = typer.Option(None, "--until", help="ISO-8601 timestamp, exclusive"),
    limit: int = typer.Option(100, "--limit", min=1, max=1000, help="Maximum rows"),
    csv_out: bool = typer.Option(False, "--csv", help="Print the CSV export"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List Wallet Purchases across every user, newest first."""
    filters = {
        "user_id": user,
        "agent_id": agent,
        "merchant_id": merchant,
        "mandate_id": mandate,
        "state": state,
        "since": since,
        "until": until,
    }
    params: dict = {k: v for k, v in filters.items() if v is not None}
    params["limit"] = limit
    if csv_out:
        params["format"] = "csv"
    resp = api_get(f"{_FINANCE}/finance/purchases", params=params)
    if resp.status_code != 200:
        _fail(resp)
    if csv_out:
        typer.echo(resp.text, nl=False)
        return
    rows = resp.json()
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No purchases.")
        return
    for row in rows:
        typer.echo(
            f"{row['id']}  {row['reserved_at']}  {row['state']}  ${row['amount_usd']}  "
            f"{row['funding_user_id']}  {row['agent_id']}  {row['merchant_origin'] or '-'}"
        )


def _merchant_line(row: dict) -> str:
    limits = f"  daily={_usd(row['daily_usd'])} monthly={_usd(row['monthly_usd'])}" if row["daily_usd"] else ""
    return f"{row['id']}  {row['origin']}  {row['status']}{limits}"


@admin_wallet_app.command("merchants")
def merchants(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """List every Merchant with its status."""
    resp = api_get(f"{_FINANCE}/merchants")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No merchants.")
        return
    for row in rows:
        typer.echo(_merchant_line(row))


@admin_wallet_app.command("notices")
def notices(
    kind: str | None = typer.Option(None, "--kind", help="Only this notice kind, e.g. wallet.low_balance"),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help="Maximum notices"),
    before: str | None = typer.Option(None, "--before", help="Only notices created before this timestamp"),
    before_id: str | None = typer.Option(None, "--before-id", help="With --before: break a tie on the notice id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List Agent Wallet notices, delivered or not, newest first."""
    params: dict = {"kind": kind} if kind else {}
    if before:
        params["before"] = before
    if before_id:
        params["before_id"] = before_id
    params["limit"] = limit
    resp = api_get(f"{_FINANCE}/notices", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body.get("notices") or []
    if not rows:
        typer.echo("No notices.")
        return
    for row in rows:
        delivered = f"delivered {row['delivered_at']}" if row["delivered_at"] else "not delivered"
        typer.echo(f"{row['created_at']}  {row['kind']}  {row['title']}  ({delivered})")
        typer.echo(f"  {row['message']}")


def _patch_merchant(merchant_id: str, payload: dict) -> None:
    resp = api_patch(f"{_FINANCE}/merchants/{merchant_id}", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(_merchant_line(resp.json()))


@admin_wallet_merchant_app.command("block")
def merchant_block(
    merchant_id: str = typer.Argument(..., help="Merchant id"),
    reason: str = typer.Option(..., "--reason", help="Why the Merchant is blocked"),
):
    """Refuse every future Wallet Purchase from a Merchant (needs your interactive login or own full-surface PAT)."""
    _patch_merchant(merchant_id, {"status": "blocked", "reason": reason})


@admin_wallet_merchant_app.command("promote")
def merchant_promote(
    merchant_id: str = typer.Argument(..., help="Merchant id"),
    daily_usd: str = typer.Option(..., "--daily-usd", help="Daily USD ceiling for this Merchant"),
    monthly_usd: str = typer.Option(..., "--monthly-usd", help="Monthly USD ceiling for this Merchant"),
):
    """Promote a Merchant to trusted with its own spending ceilings."""
    _patch_merchant(merchant_id, {"status": "promoted", "daily_usd": daily_usd, "monthly_usd": monthly_usd})


@admin_wallet_merchant_app.command("unblock")
def merchant_unblock(merchant_id: str = typer.Argument(..., help="Merchant id")):
    """Reset a Merchant to observed, clearing its block or promotion."""
    _patch_merchant(merchant_id, {"status": "observed"})


def _toggle_wallet(action: str) -> None:
    resp = api_post(f"{_FINANCE}/{action}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    typer.echo(f"Wallet {body['address']} is now {body['status']}.")


@admin_wallet_app.command("freeze")
def freeze():
    """Freeze the wallet: every new Wallet Purchase is refused (needs your interactive login or own full-surface PAT)."""
    _toggle_wallet("freeze")


@admin_wallet_app.command("unfreeze")
def unfreeze():
    """Unfreeze the wallet so Wallet Purchases are accepted again."""
    _toggle_wallet("unfreeze")


@admin_wallet_app.command("resume-scan")
def resume_scan(
    wallet_id: str | None = typer.Option(None, "--wallet-id", help="A retired wallet's id; default the live wallet"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
):
    """Resume halted reconciliation after you checked the chain (needs your interactive login or own full-surface PAT)."""
    if not yes:
        typer.confirm(
            "Resume reconciliation? Do this only after checking the chain; the next run re-validates it.", abort=True
        )
    resp = (
        api_post(f"{_FINANCE}/resume-scan", json={"wallet_id": wallet_id})
        if wallet_id
        else api_post(f"{_FINANCE}/resume-scan")
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    typer.echo(f"Reconciliation of wallet {body['address']} on {body['network']} resumes on the next run.")
