from __future__ import annotations

import json
import re
import shlex
import sys
from enum import StrEnum
from secrets import token_bytes
from typing import Any
from urllib.parse import quote

import httpx
import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put, error_detail, get_client

_SECTION_SETUP = "Setup & controls"
_SECTION_ALLOWANCES = "Allowances & mandates"
_SECTION_PURCHASES = "Purchases & merchants"
_SECTION_REPORTS = "Reports"
_SECTION_NOTICES = "Notices"


class NoticeStatusChoice(StrEnum):
    open = "open"
    acknowledged = "acknowledged"
    resolved = "resolved"
    unresolved = "unresolved"


class NoticeEmailChoice(StrEnum):
    all = "all"
    urgent = "urgent"
    none = "none"


class TrendBasisChoice(StrEnum):
    reservation = "reservation"
    chain = "chain"


class TopDimensionChoice(StrEnum):
    merchant = "merchant"
    person = "person"
    agent = "agent"


class AccessUsageGroupChoice(StrEnum):
    user = "user"
    agent = "agent"
    group = "group"
    access = "access"
    tool = "tool"


admin_wallet_app = typer.Typer(
    help="Manage the Agent Wallet: finances, controls, operating key and chain RPC URL.", no_args_is_help=True
)
admin_wallet_key_app = typer.Typer(help="Manage the wallet's operating private key.", no_args_is_help=True)
admin_wallet_rpc_app = typer.Typer(help="Manage the chain RPC URL.", no_args_is_help=True)
admin_wallet_app.add_typer(admin_wallet_key_app, name="key", rich_help_panel=_SECTION_SETUP)
admin_wallet_allowance_app = typer.Typer(
    help="Manage per-user Spending Allowances.\n\nOn the web: /wallet/allowances", no_args_is_help=True
)
admin_wallet_app.add_typer(admin_wallet_rpc_app, name="rpc", rich_help_panel=_SECTION_SETUP)
admin_wallet_app.add_typer(admin_wallet_allowance_app, name="allowance", rich_help_panel=_SECTION_ALLOWANCES)
admin_wallet_merchant_app = typer.Typer(help="Show, block, promote or reset a Merchant.", no_args_is_help=True)
admin_wallet_app.add_typer(admin_wallet_merchant_app, name="merchant", rich_help_panel=_SECTION_PURCHASES)
admin_wallet_mandate_app = typer.Typer(help="Show or revoke any user's Spending Mandate.", no_args_is_help=True)
admin_wallet_app.add_typer(admin_wallet_mandate_app, name="mandate", rich_help_panel=_SECTION_ALLOWANCES)
admin_wallet_notice_app = typer.Typer(
    help="Read, acknowledge or resolve one Agent Wallet notice.", no_args_is_help=True
)
admin_wallet_app.add_typer(admin_wallet_notice_app, name="notice", rich_help_panel=_SECTION_NOTICES)
admin_wallet_access_app = typer.Typer(
    help="Review, revoke, narrow, unlock, reprovision or test Purchased Access.", no_args_is_help=True
)
admin_wallet_app.add_typer(admin_wallet_access_app, name="access", rich_help_panel=_SECTION_PURCHASES)
admin_wallet_catalog_app = typer.Typer(
    help="Manage the server's copy of the x402 discovery catalog.\n\nThis is the copy `agnes wallet discover` searches.",
    no_args_is_help=True,
)
admin_wallet_app.add_typer(admin_wallet_catalog_app, name="catalog", rich_help_panel=_SECTION_PURCHASES)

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
    """Store a network's chain RPC URL.

    Hidden prompt; the URL usually embeds a provider key."""
    url = typer.prompt("Chain RPC URL", hide_input=True)
    payload = {"url": url} if network is None else {"url": url, "network": network}
    resp = api_put(f"{_API}/rpc-url", json=payload)
    if resp.status_code not in (200, 204):
        _fail(resp)
    target = network or "the configured network"
    typer.echo(f"Chain RPC URL for {target} stored (encrypted in the server vault).")


@admin_wallet_app.command("secrets", rich_help_panel=_SECTION_SETUP)
def secrets(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show whether the key and RPC URL are set, and the active wallet address.

    Never prints a value."""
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


def _fail_with_hint(resp, hint: str) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    if resp.status_code == 404:
        typer.echo(f"Hint: {hint}", err=True)
    raise typer.Exit(1)


def _get_ok(path: str, params: dict | None = None) -> Any:
    resp = api_get(path) if params is None else api_get(path, params=params)
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _collect(path: str, params: dict, key: str, follow: bool) -> dict:
    body = _get_ok(path, params)
    if not follow:
        return body
    rows = list(body[key])
    first_as_of = body["as_of"]
    while body["next_cursor"]:
        body = _get_ok(path, {**params, "cursor": body["next_cursor"]})
        rows.extend(body[key])
    return {**body, key: rows, "first_as_of": first_as_of}


_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_LINE_BREAKS = re.compile(r"[\t\n\r]+")


def _plain(text: str | None) -> str:
    if text is None:
        return "-"
    return _CONTROL_CHARACTERS.sub("", _LINE_BREAKS.sub(" ", text))


def _stream_csv(path: str, params: dict) -> None:
    try:
        with (
            get_client(timeout=300.0) as client,
            client.stream("GET", path, params={**params, "format": "csv"}) as resp,
        ):
            if resp.status_code != 200:
                body = resp.read().decode(errors="replace")
                typer.echo(f"Error ({resp.status_code}): {body}", err=True)
                raise typer.Exit(1)
            sink = sys.stdout.buffer
            for chunk in resp.iter_bytes():
                sink.write(chunk)
            sink.flush()
            as_of = resp.headers.get("X-Export-As-Of") or "not reported"
    except httpx.HTTPError as exc:
        typer.echo(f"Error: cannot reach the server: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"filters: {json.dumps(params, sort_keys=True)}", err=True)
    typer.echo(f"as of: {as_of}", err=True)


def _reject_with_csv(**flags: object) -> None:
    given = [name for name, value in flags.items() if value]
    if given:
        typer.echo(f"Error: --csv is the uncapped export and takes no {', '.join(given)}.", err=True)
        raise typer.Exit(2)


def _usd(value: str | None) -> str:
    return "-" if value is None else f"${value}"


def _known(value: str | None, reason: str | None) -> str:
    return f"${value}" if value is not None else f"unknown ({reason or 'not reported'})"


def _who(ref: dict | None) -> str:
    if ref is None:
        return "-"
    if ref.get("deleted"):
        return f"deleted user ({ref['id']})"
    name, email = (
        _plain(ref.get("name")) if ref.get("name") else None,
        _plain(ref.get("email")) if ref.get("email") else None,
    )
    if name and email:
        return f"{name} <{email}>"
    return name or email or ref["id"]


def _agent(ref: dict | None) -> str:
    if ref is None:
        return "-"
    if ref.get("deleted"):
        return f"deleted agent ({ref['id']})"
    return _plain(ref["name"]) if ref.get("name") else ref["id"]


def _source() -> None:
    typer.echo("source: server")


def _page_footer(body: dict, shown: int) -> None:
    if body.get("first_as_of") and body["first_as_of"] != body["as_of"]:
        typer.echo(f"pages read between {body['first_as_of']} and {body['as_of']}")
    if body["last_page"]:
        typer.echo(f"{shown} of {body['total']} (last page, as of {body['as_of']})")
    else:
        typer.echo(f"{shown} of {body['total']} (as of {body['as_of']}); next page: --cursor {body['next_cursor']}")


def _exposure_text(exposure: dict) -> str:
    return (
        f"reserved ${exposure['reserved_usd']}, signed ${exposure['signed_usd']} "
        f"in {exposure['count']} purchases (as of {exposure['as_of']})"
    )


def _print_exposure(body: dict) -> None:
    if body.get("exposure_before") is not None:
        typer.echo(f"exposure before: {_exposure_text(body['exposure_before'])}")
    typer.echo(f"exposure after: {_exposure_text(body['exposure'])}")
    if body.get("after_is_current") is False:
        typer.echo("Warning: the record changed again after this action; read it again before acting further.")


def _allowance_text(row: dict) -> str:
    state = "frozen" if row["frozen"] else "active"
    return f"daily=${row['daily_usd']} monthly=${row['monthly_usd']} {state}"


def _allowance_change(before: dict | None, after: dict) -> list[str]:
    if before is None:
        return [f"none → {_allowance_text(after)}"]
    changes = [
        f"{label}: {old} → {new}"
        for label, old, new in (
            ("daily", f"${before['daily_usd']}", f"${after['daily_usd']}"),
            ("monthly", f"${before['monthly_usd']}", f"${after['monthly_usd']}"),
            ("state", "frozen" if before["frozen"] else "active", "frozen" if after["frozen"] else "active"),
        )
        if old != new
    ]
    return changes or [f"unchanged: {_allowance_text(after)}"]


@admin_wallet_allowance_app.command("set")
def allowance_set(
    user: str = typer.Argument(..., help="User id or email"),
    daily: str = typer.Option(..., "--daily", help="Daily USD ceiling, e.g. 2 or 0.5"),
    monthly: str = typer.Option(..., "--monthly", help="Monthly USD ceiling"),
    frozen: bool = typer.Option(False, "--frozen", help="Freeze the user's spending"),
    reason: str | None = typer.Option(None, "--reason", help="Why the user is frozen; required to freeze"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Set a user's Spending Allowance.

    Needs your interactive login or own full-surface personal access token."""
    if reason is not None and not frozen:
        typer.echo("Error: --reason explains a freeze; add --frozen.", err=True)
        raise typer.Exit(2)
    payload: dict = {"daily_usd": daily, "monthly_usd": monthly, "frozen": frozen}
    if reason is not None:
        payload["frozen_reason"] = reason
    resp = api_put(f"{_FINANCE}/allowances/{quote(user, safe='@')}", json=payload)
    if resp.status_code != 200:
        _fail_with_hint(resp, "find the person with `agnes admin wallet people <name or email>`.")
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    after = body["after"]
    typer.echo(f"Spending Allowance of {_who(after['user'])}:")
    for line in _allowance_change(body["before"], after):
        typer.echo(f"  {line}")
    if after["frozen"] and after.get("frozen_reason"):
        typer.echo(f"  frozen reason: {_plain(after['frozen_reason'])}")
    _print_exposure(body)


def _allowance_freeze(user: str, payload: dict, as_json: bool) -> None:
    resp = api_put(f"{_FINANCE}/allowances/{quote(user, safe='@')}/freeze", json=payload)
    if resp.status_code != 200:
        _fail_with_hint(resp, "find the person with `agnes admin wallet people <name or email>`.")
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    after = body["after"]
    typer.echo(f"Spending Allowance of {_who(after['user'])}:")
    for line in _allowance_change(body["before"], after):
        typer.echo(f"  {line}")
    if after["frozen"] and after.get("frozen_reason"):
        typer.echo(f"  frozen reason: {_plain(after['frozen_reason'])}")
    _print_exposure(body)


@admin_wallet_allowance_app.command("freeze")
def allowance_freeze(
    user: str = typer.Argument(..., help="User id or email"),
    reason: str = typer.Option(..., "--reason", help="Why the person is frozen; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Freeze a person's spending without touching their limits.

    Needs your interactive login or own full-surface personal access token."""
    _allowance_freeze(user, {"frozen": True, "reason": reason}, as_json)


@admin_wallet_allowance_app.command("unfreeze")
def allowance_unfreeze(
    user: str = typer.Argument(..., help="User id or email"),
    reason: str | None = typer.Option(None, "--reason", help="Why; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Unfreeze a person's spending without touching their limits."""
    _allowance_freeze(user, {"frozen": False} if reason is None else {"frozen": False, "reason": reason}, as_json)


@admin_wallet_allowance_app.command("list")
def allowance_list(
    limit: int | None = typer.Option(None, "--limit", min=1, help="Show at most this many; default all"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List every user's Spending Allowance with today's and this month's usage.

    Runs on the server: wallet state is never pulled locally."""
    everyone = _get_ok(f"{_FINANCE}/allowances")
    rows = everyone if limit is None else everyone[:limit]
    if as_json:
        body = {"allowances": rows, "total": len(everyone), "complete": len(rows) == len(everyone)}
        typer.echo(json.dumps(body, indent=2))
        return
    if not rows:
        typer.echo("No allowances.")
    for row in rows:
        typer.echo(
            f"{_who(row['user'])}  {_allowance_text(row)}  "
            f"today ${row['used_today_usd']} used + ${row['pending_today_usd']} pending of ${row['daily_usd']}  "
            f"month ${row['used_month_usd']} used + ${row['pending_month_usd']} pending of ${row['monthly_usd']}"
        )
    if rows:
        typer.echo("usage by reservation date, UTC")
    more = "" if len(rows) == len(everyone) else "; raise --limit to see the rest"
    typer.echo(f"{len(rows)} of {len(everyone)} allowances{more}")
    _source()


@admin_wallet_app.command("overview", rich_help_panel=_SECTION_REPORTS)
def overview(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show wallet status, figures, chain balance, reconciliation and open actions.

    Also lists recent activity. Runs on the server."""
    body = _get_ok(f"{_FINANCE}/overview")
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    current, chain, recon = body["current"], body["chain"], body["reconciliation"]
    typer.echo(f"wallet: {body['address']} on {body['network']} ({body['funds']} funds, {body['asset']})")
    status = f"status: {body['status']}"
    if body["status_changed_by"] is not None:
        status += f" by {_who(body['status_changed_by'])} at {body['status_changed_at']}"
    if body["status_reason"]:
        status += f": {_plain(body['status_reason'])}"
    typer.echo(status)
    typer.echo(f"as of: {current['as_of']}")
    typer.echo(f"ledger balance: {_known(current['ledger_balance_usd'], current['ledger_unknown_reason'])}")
    typer.echo(f"available: {_known(current['available_usd'], current['ledger_unknown_reason'])}")
    typer.echo(
        f"pending: ${current['pending_usd']} ({current['pending_count']} purchases; "
        f"${current['signed_pending_usd']} signed in {current['signed_count']})"
    )
    if chain["balance_usd"] is not None:
        typer.echo(f"chain balance: ${chain['balance_usd']} (observed {chain['observed_at']})")
    else:
        typer.echo(f"chain balance: {_known(None, chain['error'])}")
    check = body.get("balance_check")
    if check is not None:
        typer.echo(f"balance check: {_balance_check_text(check)}")
    typer.echo(
        f"reconciliation: {_reconciliation_text(recon['status'], recon['checked_at'], recon['cursor_block'], recon['halted_reason'])}"
        + _scan_progress_text(
            recon.get("checked_through"), recon.get("failure"), recon.get("failed_at"), recon.get("failure_detail")
        )
    )
    typer.echo(
        f"settled today: ${body['settled_today_usd']}  this month: ${body['settled_month_usd']} (reservation date, UTC)"
    )
    if body["last_deposit"]:
        deposit = body["last_deposit"]
        typer.echo(f"last deposit: ${deposit['amount_usd']} at {deposit['at']}")
    _echo_items(
        "needs action",
        body["action_items"],
        body["action_truncated"],
        "agnes admin wallet notices --status unresolved",
    )
    _echo_items("recent activity", body["activity_items"], body["activity_truncated"], "agnes admin wallet notices")
    _source()


def _balance_check_text(check: dict) -> str:
    if check["status"] == "shortfall":
        return f"SHORTFALL ${check['shortfall_usd']} below the amount Agnes can account for (block {check['block']})"
    if check["status"] == "unknown":
        return f"unknown ({check['unknown_reason']})"
    return f"ok (block {check['block']})"


def _echo_items(heading: str, items: list[dict], truncated: bool, more_command: str) -> None:
    if not items:
        return
    typer.echo(f"{heading}:")
    for item in items:
        text = item.get("detail") or item.get("message")
        detail = f": {_plain(text)}" if text else ""
        typer.echo(f"  [{item['severity']}] {_plain(item['title'])}{detail}")
    if truncated:
        typer.echo(f"  more not shown; list them with `{more_command}`")


def _reconciliation_text(status: str, checked_at: str | None, block: int | None, halted: str | None) -> str:
    checked = f"checked {checked_at}" if checked_at else "never checked"
    reconciled = f"block {block}" if block is not None else "no reconciled block"
    text = f"{status}, {checked}, {reconciled}"
    return f"{text}; halted: {_plain(halted)}" if halted else text


def _scan_progress_text(
    checked_through: str | None, failure: str | None, failed_at: str | None, detail: str | None = None
) -> str:
    text = f"; payments checked through {checked_through}" if checked_through else ""
    if failure:
        text += f"; last scan failed since {failed_at}: {_plain(failure)}"
        if detail:
            text += f" ({_plain(detail)})"
    return text


def _purchase_line(row: dict) -> str:
    merchant = _plain(row["merchant"]["origin"]) if row["merchant"] else "-"
    return (
        f"{row['id']}  {row['reserved_at']}  {row['payment_state']}  {row['delivery_outcome']}  "
        f"${row['amount_usd']}  {_who(row['funding_user'])}  {_agent(row['agent'])}  {merchant}"
    )


@admin_wallet_app.command("purchases", rich_help_panel=_SECTION_PURCHASES)
def purchases(
    user: str | None = typer.Option(None, "--user", help="Funding User id"),
    agent: str | None = typer.Option(None, "--agent", help="Agent id"),
    merchant: str | None = typer.Option(None, "--merchant", help="Merchant id"),
    mandate: str | None = typer.Option(None, "--mandate", help="Spending Mandate id"),
    state: list[str] = typer.Option(
        [], "--state", help="reserved, signed, settled, released or refused; repeat for several"
    ),
    since: str | None = typer.Option(None, "--since", help="Reservation date from, ISO-8601 (UTC when no offset)"),
    until: str | None = typer.Option(None, "--until", help="Reservation date until, exclusive"),
    search: str | None = typer.Option(
        None, "--search", help="Only purchases whose merchant, purpose, agent or Funding User holds every word"
    ),
    sort: str | None = typer.Option(None, "--sort", help="reserved_at (default) or amount"),
    order: str | None = typer.Option(None, "--order", help="desc (default) or asc"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from a previous page's next cursor"),
    limit: int | None = typer.Option(None, "--limit", min=1, max=200, help="Rows per page (server default 50)"),
    follow: bool = typer.Option(False, "--all", help="Follow next cursors to the last page"),
    csv_out: bool = typer.Option(False, "--csv", help="Stream the uncapped CSV export to stdout"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List Wallet Purchases across every user, newest first.

    Runs on the server: wallet records are never pulled locally."""
    filters = {
        "user_id": user,
        "agent_id": agent,
        "merchant_id": merchant,
        "mandate_id": mandate,
        "state": state or None,
        "since": since,
        "until": until,
        "q": search,
        "sort": sort,
        "order": order,
    }
    params: dict = {k: v for k, v in filters.items() if v is not None}
    path = f"{_FINANCE}/finance/purchases"
    if csv_out:
        _reject_with_csv(**{"--all": follow, "--cursor": cursor, "--limit": limit, "--json": as_json})
        _stream_csv(path, params)
        return
    if cursor is not None:
        params["cursor"] = cursor
    if limit is not None:
        params["limit"] = limit
    body = _collect(path, params, "purchases", follow)
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body["purchases"]
    if not rows:
        typer.echo("No purchases.")
    for row in rows:
        typer.echo(_purchase_line(row))
    _page_footer(body, len(rows))
    _source()


@admin_wallet_app.command("purchase", rich_help_panel=_SECTION_PURCHASES)
def purchase(
    purchase_id: str = typer.Argument(..., help="Wallet Purchase id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show one Wallet Purchase with its timeline, settlement and delivery.

    Runs on the server."""
    resp = api_get(f"{_FINANCE}/finance/purchases/{quote(purchase_id, safe='')}")
    if resp.status_code != 200:
        _fail_with_hint(resp, "find the id with `agnes admin wallet purchases`.")
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"purchase {body['id']}  {body['payment_state']}  ${body['amount_usd']} on {body['network']}")
    typer.echo(f"funding user: {_who(body['funding_user'])}")
    typer.echo(f"agent: {_agent(body['agent'])}")
    if body["merchant"]:
        typer.echo(f"merchant: {_plain(body['merchant']['origin'])} ({body['merchant']['id']})")
    typer.echo(f"url: {_plain(body['url'])}")
    typer.echo(f"purpose: {_plain(body['purpose'])}")
    typer.echo(f"expected deliverable: {_plain(body['expected_deliverable'])}")
    mandate = body["mandate"]
    if mandate:
        typer.echo(
            f"mandate: {mandate['id']} ({_plain(mandate['task'])}, ${mandate['amount_usd']}, "
            f"period {mandate['period']}, {mandate['status']})"
        )
    typer.echo("timeline:")
    for event in body["timeline"]:
        detail = f"  {_plain(event['detail'])}" if event["detail"] else ""
        typer.echo(f"  {event['event']}  {event['at'] or 'time not recorded'}{detail}")
    settlement = body["settlement"]
    if settlement:
        block = settlement["block_number"] if settlement["block_number"] is not None else "unknown"
        typer.echo(
            f"settlement: tx {settlement['tx_hash']}, block {block}, "
            f"at {settlement['block_time'] or 'time not recorded'}"
        )
        if settlement["explorer_url"]:
            typer.echo(f"  {settlement['explorer_url']}")
    delivery = body["delivery"]
    status = f"merchant answered {delivery['response_status']}" if delivery["response_status"] else "no merchant answer"
    retained = f"body retained ({delivery['body_bytes']} bytes)" if delivery["body_retained"] else "body not retained"
    truncated = ", truncated" if delivery["truncated"] else ""
    typer.echo(f"delivery: {delivery['outcome']} ({status}, {retained}{truncated})")
    if body["refusal"]:
        typer.echo(f"refusal: {_plain(body['refusal'])}")
    technical = body["technical"]
    typer.echo(
        f"technical: method {technical['method']}, attempts {technical['send_attempts']}, "
        f"session {technical['session_id'] or '-'}, turn {technical['turn_id'] or '-'}"
    )
    _source()


@admin_wallet_app.command("reconciliation", rich_help_panel=_SECTION_REPORTS)
def reconciliation(
    since: str | None = typer.Option(
        None, "--since", help="Chain-date start, ISO-8601 (UTC when no offset), e.g. 2026-10-01T00:00:00Z"
    ),
    until: str | None = typer.Option(None, "--until", help="Chain-date end, exclusive; both default to this UTC month"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show period cash by chain date, the reservation bridge and reconciliation.

    Runs on the server."""
    params = {k: v for k, v in {"since": since, "until": until}.items() if v is not None}
    body = _get_ok(f"{_FINANCE}/finance/reconciliation", params)
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    period, bridge, current = body["period"], body["period"]["bridge"], body["current"]
    through = period.get("reconciled_through")
    complete = "" if period["complete"] else f"; period incomplete; reconciled through {through or 'nothing yet'}"
    typer.echo(
        f"period: {period['since']} → {period['until']} (UTC, chain date, {body['asset']} on {body['network']}), "
        f"as of {period['as_of']}{complete}"
    )
    typer.echo(f"opening: {_known(period['opening_usd'], period['opening_unknown_reason'])}")
    typer.echo(f"deposits: ${period['deposits_usd']} ({period['deposit_count']})")
    typer.echo(f"settled outflows: ${period['settled_outflows_usd']} ({period['settled_count']})")
    typer.echo(f"unexplained outflows: ${period['unexplained_outflows_usd']} ({period['unexplained_count']})")
    typer.echo(f"adjustments: ${period['adjustments_usd']}")
    typer.echo(f"closing ledger: {_known(period['closing_ledger_usd'], period['closing_unknown_reason'])}")
    typer.echo(f"recorded-time entries: {period['recorded_basis_entries']}")
    typer.echo("bridge from reservation date to chain date:")
    typer.echo(f"  reserved in period, settled: ${bridge['reserved_in_period_settled_usd']}")
    typer.echo(f"  settled in period: ${bridge['settled_in_period_usd']}")
    typer.echo(f"  reserved before, settled in period: ${bridge['reserved_before_settled_in_usd']}")
    typer.echo(f"  reserved in period, settled after: ${bridge['reserved_in_settled_after_usd']}")
    typer.echo(f"  reserved in period, still pending: ${bridge['reserved_in_still_pending_usd']}")
    typer.echo(f"current (as of {current['as_of']}):")
    typer.echo(f"  ledger balance: {_known(current['ledger_balance_usd'], current['ledger_unknown_reason'])}")
    typer.echo(
        f"  pending: ${current['pending_usd']} ({current['pending_count']} purchases; "
        f"${current['signed_pending_usd']} signed in {current['signed_count']})"
    )
    typer.echo(f"  available: {_known(current['available_usd'], current['ledger_unknown_reason'])}")
    if current["chain_balance_usd"] is not None:
        typer.echo(f"  chain balance: ${current['chain_balance_usd']} (observed {current['chain_observed_at']})")
    else:
        typer.echo(f"  chain balance: {_known(None, current['chain_error'])}")
    difference = current["unreconciled_difference_usd"]
    typer.echo(
        "  unreconciled difference: "
        + (
            _usd(difference)
            if difference is not None
            else _known(None, current["unreconciled_difference_unknown_reason"])
        )
    )
    typer.echo(
        "  reconciliation: "
        + _reconciliation_text(
            current["reconciliation_status"],
            current["scan_checked_at"],
            current["reconciled_through_block"],
            current["halted_reason"],
        )
        + _scan_progress_text(
            current.get("checked_through"),
            current.get("scan_failure"),
            current.get("scan_failed_at"),
            current.get("scan_failure_detail"),
        )
    )
    _source()


@admin_wallet_app.command("ledger", rich_help_panel=_SECTION_REPORTS)
def ledger(
    since: str | None = typer.Option(None, "--since", help="Chain-date start, ISO-8601 (UTC when no offset)"),
    until: str | None = typer.Option(None, "--until", help="Chain-date end, exclusive"),
    kind: str | None = typer.Option(None, "--kind", help="topup, purchase or outflow_unexplained"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from a previous page's next cursor"),
    limit: int | None = typer.Option(None, "--limit", min=1, max=200, help="Rows per page (server default 50)"),
    follow: bool = typer.Option(False, "--all", help="Follow next cursors to the last page"),
    csv_out: bool = typer.Option(False, "--csv", help="Stream the uncapped CSV export to stdout"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List wallet ledger entries by chain date, newest first.

    Runs on the server."""
    params: dict = {k: v for k, v in {"since": since, "until": until, "kind": kind}.items() if v is not None}
    path = f"{_FINANCE}/finance/ledger"
    if csv_out:
        _reject_with_csv(**{"--all": follow, "--cursor": cursor, "--limit": limit, "--json": as_json})
        _stream_csv(path, params)
        return
    if cursor is not None:
        params["cursor"] = cursor
    if limit is not None:
        params["limit"] = limit
    body = _collect(path, params, "entries", follow)
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body["entries"]
    if not rows:
        typer.echo("No ledger entries.")
    for row in rows:
        typer.echo(
            f"{row['id']}  {row['occurred_at']}  {row['time_basis']}  {row['kind']}  {row['amount_usd']} USD  "
            f"{row['purchase_id'] or '-'}  {row['tx_hash'] or '-'}"
        )
    _page_footer(body, len(rows))
    _source()


@admin_wallet_app.command("exposure", rich_help_panel=_SECTION_REPORTS)
def exposure(
    scope: str = typer.Option(..., "--scope", help="wallet, user, mandate or merchant"),
    entity_id: str | None = typer.Option(None, "--id", help="The scope's id; defaults to the live wallet for wallet"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show the Remaining Exposure of a wallet, user, mandate or merchant.

    Runs on the server."""
    params = {"scope": scope} if entity_id is None else {"scope": scope, "id": entity_id}
    resp = api_get(f"{_FINANCE}/finance/exposure", params=params)
    if resp.status_code != 200:
        _fail_with_hint(
            resp,
            "find the id with `agnes admin wallet funding-users`, `mandates` or `merchants`.",
        )
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"{body['scope']} {body['id']}: {_exposure_text(body)}")
    _source()


def _mandate_line(row: dict) -> str:
    remaining = (
        f"remaining ${row['mandate_remaining_usd']}"
        if row["mandate_remaining_usd"] is not None
        else f"remaining n/a ({row['status']})"
    )
    return (
        f"{row['id']}  {row['status']}  {_who(row['funding_user'])}  {_agent(row['agent'])}  {_plain(row['task'])}  "
        f"${row['settled_usd']} settled + ${row['pending_usd']} pending of ${row['amount_usd']} "
        f"({row['usage_window']['kind']})  {remaining}  expires {row['expires_at']}"
    )


@admin_wallet_app.command("mandates", rich_help_panel=_SECTION_ALLOWANCES)
def mandates(
    status: str | None = typer.Option(None, "--status", help="active, revoked or expired"),
    user: str | None = typer.Option(None, "--user", help="Funding User id"),
    agent: str | None = typer.Option(None, "--agent", help="Agent id"),
    mandate: str | None = typer.Option(None, "--mandate", help="Only this mandate id"),
    search: str | None = typer.Option(
        None, "--search", help="Only mandates whose task, agent or Funding User holds every word"
    ),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from a previous page's next cursor"),
    limit: int | None = typer.Option(None, "--limit", min=1, max=200, help="Rows per page (server default 50)"),
    follow: bool = typer.Option(False, "--all", help="Follow next cursors to the last page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List every user's Spending Mandates with usage and effective limits.

    Runs on the server."""
    params: dict = {
        k: v
        for k, v in {"status": status, "user_id": user, "agent_id": agent, "mandate_id": mandate, "q": search}.items()
        if v is not None
    }
    if cursor is not None:
        params["cursor"] = cursor
    if limit is not None:
        params["limit"] = limit
    body = _collect(f"{_FINANCE}/finance/mandates", params, "mandates", follow)
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body["mandates"]
    if not rows:
        typer.echo("No mandates.")
    for row in rows:
        typer.echo(_mandate_line(row))
    _page_footer(body, len(rows))
    _source()


@admin_wallet_mandate_app.command("show")
def mandate_show(
    mandate_id: str = typer.Argument(..., help="Spending Mandate id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show one Spending Mandate with its usage window, limits and revocation.

    Runs on the server; the task is untrusted text."""
    resp = api_get(f"{_FINANCE}/finance/mandates/{quote(mandate_id, safe='')}")
    if resp.status_code != 200:
        _fail_with_hint(resp, "find the id with `agnes admin wallet mandates`.")
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2))
        return
    window, limits = row["usage_window"], row["effective_limits"]
    typer.echo(f"Mandate {row['id']}: {row['status']}")
    typer.echo(f"  funding user: {_who(row['funding_user'])}")
    typer.echo(f"  agent: {_agent(row['agent'])}")
    typer.echo(f"  task: {_plain(row['task'])}")
    typer.echo(f"  amount: ${row['amount_usd']} ({row['period']})")
    typer.echo(f"  usage window: {window['kind']} {window['start'] or '-'} → {window['end'] or '-'}")
    remaining = (
        f"${row['mandate_remaining_usd']}" if row["mandate_remaining_usd"] is not None else f"n/a ({row['status']})"
    )
    typer.echo(f"  settled ${row['settled_usd']}  pending ${row['pending_usd']}  remaining {remaining}")
    typer.echo(f"  per-purchase cap: {_usd(row['per_purchase_cap_usd'])}")
    typer.echo(f"  wallet max purchase: {_usd(limits['wallet_max_purchase_usd'])}")
    typer.echo(f"  allowance left today: {_usd(limits['allowance_remaining_today_usd'])}")
    typer.echo(f"  allowance left this month: {_usd(limits['allowance_remaining_month_usd'])}")
    if limits["allowance_frozen"]:
        typer.echo("  allowance: frozen")
    typer.echo(f"  wallet available: {_known(limits['wallet_available_usd'], 'not reported')}")
    typer.echo(f"  wallet status: {limits['wallet_status']}")
    if limits["merchant_limits_apply"]:
        typer.echo("  merchant limits apply per merchant at purchase time")
    typer.echo(f"  expires {row['expires_at'] or '-'}  created {row['created_at']}")
    if row["revoked_at"]:
        typer.echo(f"  revoked by {_who(row['revoked_by'])} at {row['revoked_at']}")
    if row["revoke_reason"]:
        typer.echo(f"  reason: {_plain(row['revoke_reason'])}")
    typer.echo(f"  purchases: agnes admin wallet purchases --mandate {shlex.quote(row['id'])}")
    _source()


@admin_wallet_mandate_app.command("revoke")
def mandate_revoke(
    mandate_id: str = typer.Argument(..., help="Spending Mandate id"),
    reason: str = typer.Option(..., "--reason", help="Why the mandate is revoked; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Revoke any user's Spending Mandate.

    Needs your interactive login or own full-surface personal access token."""
    resp = api_put(f"{_FINANCE}/finance/mandates/{quote(mandate_id, safe='')}/revocation", json={"reason": reason})
    if resp.status_code != 200:
        _fail_with_hint(resp, "find the id with `agnes admin wallet mandates`.")
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Mandate {body['after']['id']}: {body['before']['status']} → {body['after']['status']}")
    if body["after"]["revoke_reason"]:
        typer.echo(f"reason: {_plain(body['after']['revoke_reason'])}")
    _print_exposure(body)


def _people(path: str, q: str, limit: int, as_json: bool) -> None:
    rows = _get_ok(path, {"q": q, "limit": limit})
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No people found.")
    for row in rows:
        typer.echo(f"{row['id']}  {_who(row)}")
    _source()


@admin_wallet_app.command("funding-users", rich_help_panel=_SECTION_REPORTS)
def funding_users(
    q: str = typer.Argument(..., help="Name or email fragment, at least 2 characters"),
    limit: int = typer.Option(10, "--limit", min=1, max=10, help="Maximum people"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List people who hold an allowance or funded a purchase.

    For filtering records. Runs on the server."""
    _people(f"{_FINANCE}/finance/funding-users", q, limit, as_json)


@admin_wallet_app.command("people", rich_help_panel=_SECTION_ALLOWANCES)
def people(
    q: str = typer.Argument(..., help="Name or email fragment, at least 2 characters"),
    limit: int = typer.Option(10, "--limit", min=1, max=10, help="Maximum people"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List active people you can give a Spending Allowance.

    Runs on the server."""
    _people(f"{_FINANCE}/people", q, limit, as_json)


def _merchant_line(row: dict) -> str:
    limits = f"  daily={_usd(row['daily_usd'])} monthly={_usd(row['monthly_usd'])}" if row["daily_usd"] else ""
    return f"{row['id']}  {_plain(row['origin'])}  {row['status']}{limits}"


@admin_wallet_app.command("merchants", rich_help_panel=_SECTION_PURCHASES)
def merchants(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """List every Merchant with its status.

    Runs on the server."""
    rows = _get_ok(f"{_FINANCE}/merchants")
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No merchants.")
    for row in rows:
        typer.echo(_merchant_line(row))
    _source()


@admin_wallet_app.command("notices", rich_help_panel=_SECTION_NOTICES)
def notices(
    kind: str | None = typer.Option(None, "--kind", help="Only this notice kind, e.g. wallet.low_balance"),
    status: NoticeStatusChoice | None = typer.Option(None, "--status", help="Only this status"),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help="Maximum notices"),
    before: str | None = typer.Option(None, "--before", help="Only notices created before this timestamp"),
    before_id: str | None = typer.Option(None, "--before-id", help="With --before: break a tie on the notice id"),
    search: str | None = typer.Option(None, "--search", help="Only notices whose title or message holds every word"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List Agent Wallet notices, delivered or not, newest first."""
    params: dict = {"kind": kind} if kind else {}
    if search:
        params["q"] = search
    if status:
        params["status"] = status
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
        state = f"{row['status']}  " if row.get("status") else ""
        typer.echo(f"{row['created_at']}  {row['id']}  {state}{row['kind']}  {_plain(row['title'])}  ({delivered})")
        typer.echo(f"  {_plain(row['message'])}")


def _notice_path(notice_id: str, tail: str = "") -> str:
    return f"{_FINANCE}/notices/{quote(notice_id, safe='')}{tail}"


def _notice_workflow(row: dict) -> list[str]:
    lines = []
    if row["acknowledged_at"]:
        lines.append(f"acknowledged by {_who(row['acknowledged_by'])} at {row['acknowledged_at']}")
    if row["resolved_at"]:
        resolver = "Agnes (automatic)" if row.get("resolved_automatically") else _who(row["resolved_by"])
        lines.append(f"resolved by {resolver} at {row['resolved_at']}")
    if row["resolution_note"]:
        lines.append(f"note: {_plain(row['resolution_note'])}")
    return lines


@admin_wallet_notice_app.command("show")
def notice_show(
    notice_id: str = typer.Argument(..., help="Notice id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show one Agent Wallet notice with its workflow state and payload.

    Runs on the server; title, message, note and payload are untrusted text."""
    resp = api_get(_notice_path(notice_id))
    if resp.status_code != 200:
        _fail_with_hint(resp, "find the id with `agnes admin wallet notices`.")
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2))
        return
    typer.echo(f"Notice {row['id']}: {_plain(row['title'])}")
    typer.echo(f"  {row['severity']}  {row['kind']}  {row['status']}  created {row['created_at']}")
    typer.echo(f"  incident: {row['incident_key']}")
    typer.echo(f"  {_plain(row['message'])}")
    delivered = f"delivered {row['delivered_at']}" if row["delivered_at"] else "not delivered"
    typer.echo(f"  {delivered}")
    for line in _notice_workflow(row):
        typer.echo(f"  {line}")
    typer.echo(f"  payload: {_plain(json.dumps(row['payload'], sort_keys=True))}")
    _source()


def _notice_change(resp, as_json: bool) -> None:
    if resp.status_code != 200:
        _fail_with_hint(resp, "find the id with `agnes admin wallet notices`.")
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    before, after = body["before"], body["after"]
    typer.echo(f"Notice {after['id']}: {before['status']} → {after['status']}")
    for line in _notice_workflow(after):
        typer.echo(f"  {line}")
    if body["after_is_current"] is False:
        typer.echo("Warning: the notice changed again after this action; read it again before acting further.")


@admin_wallet_notice_app.command("ack")
def notice_ack(
    notice_id: str = typer.Argument(..., help="Notice id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Acknowledge a notice to record that you saw it.

    The condition it reports stays until it ends. Needs your interactive login or own full-surface personal access token."""
    _notice_change(api_put(_notice_path(notice_id, "/acknowledgement")), as_json)


@admin_wallet_notice_app.command("resolve")
def notice_resolve(
    notice_id: str = typer.Argument(..., help="Notice id"),
    note: str = typer.Option(..., "--note", help="What was done, 1-1000 characters; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Resolve a notice with a note; other notices and live conditions stay.

    Needs your interactive login or own full-surface personal access token."""
    _notice_change(api_put(_notice_path(notice_id, "/resolution"), json={"note": note}), as_json)


@admin_wallet_app.command("notice-settings", rich_help_panel=_SECTION_NOTICES)
def notice_settings(
    email: NoticeEmailChoice | None = typer.Option(
        None,
        "--email",
        help="Set which of your notices are also emailed; omit to only read",
    ),
    mute: list[str] = typer.Option(
        [], "--mute", help="Hide an informational notice kind from your Recent activity and delivery (repeatable)"
    ),
    unmute: list[str] = typer.Option([], "--unmute", help="Show a hidden notice kind again (repeatable)"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show your own Agent Wallet email preference and which notices you receive.

    Also shows hidden notice kinds and whether email works."""
    path = f"{_FINANCE}/notice-settings"
    payload: dict[str, Any] = {}
    if email is not None:
        payload["email_mode"] = email
    if mute or unmute:
        current = api_get(path)
        if current.status_code != 200:
            _fail(current)
        payload["muted_kinds"] = sorted((set(current.json()["muted_kinds"]) | set(mute)) - set(unmute))
    resp = api_put(path, json=payload) if payload else api_get(path)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"email: {body['email_mode']}")
    typer.echo(f"hidden notice kinds: {', '.join(body['muted_kinds']) or 'none'}")
    typer.echo(f"hideable notice kinds: {', '.join(k['kind'] for k in body['mutable_kinds'])}")
    typer.echo(f"eligible for: {body['eligible_for']}")
    typer.echo(f"email available: {'yes' if body['email_available'] else 'no'}")
    typer.echo(_plain(body["explanation"]))
    _source()


def _change_text(change_pct: str | None) -> str:
    if change_pct is None:
        return "unknown (no spend in the previous period)"
    return f"{change_pct}%" if change_pct.startswith("-") else f"+{change_pct}%"


@admin_wallet_app.command("trend", rich_help_panel=_SECTION_REPORTS)
def trend(
    since: str | None = typer.Option(None, "--since", help="First UTC day, YYYY-MM-DD (inclusive)"),
    until: str | None = typer.Option(None, "--until", help="UTC day the period ends before, YYYY-MM-DD (exclusive)"),
    basis: TrendBasisChoice | None = typer.Option(
        None,
        "--basis",
        help="reservation (when purchases were made, default) or chain (when cash moved)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show daily Agent Wallet spend next to the previous period.

    Runs on the server; days are UTC."""
    params = {k: v for k, v in {"since": since, "until": until, "basis": basis}.items() if v is not None}
    body = _get_ok(f"{_FINANCE}/finance/trend", params)
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"{body['basis']} date, {body['since']} to {body['until']} (exclusive, {body['timezone']})")
    for day in body["days"]:
        pending = "pending unknown" if day["pending_usd"] is None else f"pending ${day['pending_usd']}"
        typer.echo(f"{day['day']}  settled ${day['settled_usd']}  {pending}")
    pending_total = "pending unknown" if body["pending_total_usd"] is None else f"pending ${body['pending_total_usd']}"
    typer.echo(f"total: settled ${body['total_usd']}, {pending_total}")
    typer.echo(f"previous period {body['previous_since']} to {body['previous_until']}: ${body['previous_total_usd']}")
    change_label = "change" if body.get("current_period_complete", True) else "change so far"
    typer.echo(f"{change_label}: {_change_text(body['change_pct'])}")
    if body["recorded_basis_entries"]:
        typer.echo(f"{body['recorded_basis_entries']} entries are dated by when they were recorded, not by the chain")
    if body.get("reconciled_through_block") is not None:
        typer.echo(
            f"reconciled through block {body['reconciled_through_block']}, checked {body['scan_checked_at']}"
            "; later days may be incomplete"
        )
    typer.echo(f"as of {body['as_of']}")
    _source()


def _top_label(dimension: str, row: dict) -> str:
    ref = row[dimension]
    if dimension == "person":
        return _who(ref)
    if dimension == "agent":
        return _agent(ref)
    if ref is None:
        return "-"
    return _plain(ref.get("display_name") or ref.get("origin") or ref["id"])


@admin_wallet_app.command("top", rich_help_panel=_SECTION_REPORTS)
def top(
    by: TopDimensionChoice = typer.Option(..., "--by", help="Rank by this dimension"),
    since: str | None = typer.Option(None, "--since", help="First UTC day, YYYY-MM-DD (inclusive)"),
    until: str | None = typer.Option(None, "--until", help="UTC day the period ends before, YYYY-MM-DD (exclusive)"),
    limit: int | None = typer.Option(None, "--limit", min=1, max=20, help="Rows (server default 5)"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show top Agent Wallet spend by merchant, person or agent.

    Grouped by reservation date. Runs on the server; days are UTC."""
    params: dict = {"dimension": by}
    params.update({k: v for k, v in {"since": since, "until": until, "limit": limit}.items() if v is not None})
    body = _get_ok(f"{_FINANCE}/finance/top", params)
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"top {body['dimension']}, {body['since']} to {body['until']} (exclusive, {body['timezone']})")
    if not body["rows"]:
        typer.echo("No spend in this period.")
    for row in body["rows"]:
        ref = row[body["dimension"]]
        typer.echo(
            f"{ref['id'] if ref else '-'}  {_top_label(body['dimension'], row)}  settled ${row['settled_usd']}  "
            f"pending ${row['pending_usd']}  {row['purchase_count']} purchases"
        )
    typer.echo(f"as of {body['as_of']}")
    _source()


@admin_wallet_app.command("agents", rich_help_panel=_SECTION_REPORTS)
def agents(
    q: str = typer.Argument("", help="Name fragment; empty lists every agent"),
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Maximum agents"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List agents that made Wallet Purchases or hold Spending Mandates.

    For filtering records. Runs on the server."""
    rows = _get_ok(f"{_FINANCE}/finance/agents", {"q": q, "limit": limit})
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No agents found.")
    for row in rows:
        typer.echo(f"{row['id']}  {_agent(row)}")
    _source()


def _patch_merchant(merchant_id: str, payload: dict, as_json: bool) -> None:
    resp = api_patch(f"{_FINANCE}/merchants/{quote(merchant_id, safe='')}", json=payload)
    if resp.status_code != 200:
        _fail_with_hint(resp, "find the id with `agnes admin wallet merchants`.")
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    before, after = body["before"], body["after"]
    typer.echo(f"Merchant {_plain(after['origin'])} ({after['id']}): {before['status']} → {after['status']}")
    typer.echo(f"  now: {_merchant_line(after)}")
    _print_exposure(body)


@admin_wallet_merchant_app.command("show")
def merchant_show(
    merchant_id: str = typer.Argument(..., help="Merchant id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show one Merchant with its status, limits and spend.

    Runs on the server."""
    resp = api_get(f"{_FINANCE}/merchants/{quote(merchant_id, safe='')}")
    if resp.status_code != 200:
        _fail_with_hint(resp, "find the id with `agnes admin wallet merchants`.")
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2))
        return
    typer.echo(_merchant_line(row))
    typer.echo(
        f"  spent today ${row['spent_today_usd']}  this month ${row['spent_month_usd']}  "
        f"pending ${row['pending_usd']}  {row['purchase_count']} purchases"
    )
    _source()


@admin_wallet_merchant_app.command("block")
def merchant_block(
    merchant_id: str = typer.Argument(..., help="Merchant id"),
    reason: str = typer.Option(..., "--reason", help="Why the Merchant is blocked"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Refuse every future Wallet Purchase from a Merchant.

    Needs your interactive login or own full-surface personal access token."""
    _patch_merchant(merchant_id, {"status": "blocked", "reason": reason}, as_json)


@admin_wallet_merchant_app.command("promote")
def merchant_promote(
    merchant_id: str = typer.Argument(..., help="Merchant id"),
    daily_usd: str = typer.Option(..., "--daily-usd", help="Daily USD ceiling for this Merchant"),
    monthly_usd: str = typer.Option(..., "--monthly-usd", help="Monthly USD ceiling for this Merchant"),
    reason: str | None = typer.Option(None, "--reason", help="Why; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Set a Merchant's own limits (Custom limits)."""
    payload: dict = {"status": "promoted", "daily_usd": daily_usd, "monthly_usd": monthly_usd}
    if reason is not None:
        payload["reason"] = reason
    _patch_merchant(merchant_id, payload, as_json)


@admin_wallet_merchant_app.command("unblock")
def merchant_unblock(
    merchant_id: str = typer.Argument(..., help="Merchant id"),
    reason: str | None = typer.Option(None, "--reason", help="Why; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Return a Merchant to Standard limits, clearing its block or Custom limits."""
    payload: dict = {"status": "observed"}
    if reason is not None:
        payload["reason"] = reason
    _patch_merchant(merchant_id, payload, as_json)


def _wallet_control(action: str, payload: dict, as_json: bool) -> None:
    resp = api_post(f"{_FINANCE}/{action}", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    before, after = body["before"], body["after"]
    typer.echo(f"Wallet {after['address']} on {after['network']}: {before['status']} → {after['status']}")
    if before["scan_halted_reason"] != after["scan_halted_reason"]:
        typer.echo(
            f"  reconciliation halt: {before['scan_halted_reason'] or 'none'} → {after['scan_halted_reason'] or 'none'}"
        )
    if after["status_changed_by"] is not None:
        typer.echo(f"  changed by {_who(after['status_changed_by'])} at {after['status_changed_at']}")
    if after["status_reason"]:
        typer.echo(f"  reason: {_plain(after['status_reason'])}")
    _print_exposure(body)


def _with_reason(payload: dict, reason: str | None) -> dict:
    return payload if reason is None else {**payload, "reason": reason}


@admin_wallet_app.command("freeze", rich_help_panel=_SECTION_SETUP)
def freeze(
    reason: str = typer.Option(..., "--reason", help="Why the wallet is frozen; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Freeze the wallet so every new Wallet Purchase is refused.

    Needs your interactive login or own full-surface personal access token."""
    _wallet_control("freeze", {"reason": reason}, as_json)


@admin_wallet_app.command("unfreeze", rich_help_panel=_SECTION_SETUP)
def unfreeze(
    reason: str | None = typer.Option(None, "--reason", help="Why; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Unfreeze the wallet so Wallet Purchases are accepted again."""
    _wallet_control("unfreeze", _with_reason({}, reason), as_json)


@admin_wallet_app.command("resume-scan", rich_help_panel=_SECTION_SETUP)
def resume_scan(
    wallet_id: str | None = typer.Option(None, "--wallet-id", help="A retired wallet's id; default the live wallet"),
    reason: str = typer.Option(..., "--reason", help="What you checked on the chain; kept in the audit"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Resume halted reconciliation after you checked the chain.

    Needs your interactive login or own full-surface personal access token."""
    if not yes:
        typer.confirm(
            "Resume reconciliation? Do this only after checking the chain; the next run re-validates it.", abort=True
        )
    payload = {"reason": reason} if wallet_id is None else {"wallet_id": wallet_id, "reason": reason}
    _wallet_control("resume-scan", payload, as_json)


_ACCESS = f"{_FINANCE}/finance/access"
_GENERATION_LABELS = {
    "active": "active",
    "pending": "being provisioned",
    "superseded": "superseded by a renewal",
    "failed_unpaid": "failed, nothing was paid",
    "failed_paid": "failed after payment",
    "paid_lost_activation": "failed, paid but a newer generation became active first",
}


def _access_path(access_id: str, tail: str) -> str:
    return f"{_ACCESS}/{quote(access_id, safe='')}/{tail}"


def _access_fail(resp) -> None:
    from cli.commands.wallet import _access_fail as fail

    fail(resp)


def _view_lines(view: dict) -> list[str]:
    balance = f"${view['balance_usd']}" if view.get("balance_status") == "ok" else "unknown"
    lines = [
        (
            f"{view['access_id']}  {view['status']:<19}  {view['adapter']}  payer={view['funding_user_id']}"
            f"  manager={view['manager_user_id']}  agent={view['buying_agent_id']}"
            f"  expires={view.get('expires_at') or '-'}  balance={balance}"
        )
    ]
    sharing = view.get("sharing") or {}
    shared = ["everyone"] if sharing.get("everyone") else []
    shared += [f"group:{g}" for g in sharing.get("group_ids") or []]
    locked = " (locked by finance)" if sharing.get("locked") else ""
    lines.append(f"  sharing: {', '.join(shared) or 'self only'}{locked}")
    return lines


def _echo_view(view: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(view, indent=2))
        return
    for line in _view_lines(view):
        typer.echo(line)


def _finance_access_lines(view: dict) -> list[str]:
    lines = _view_lines(view)
    usage = view.get("usage") or {}
    others = ", ".join(
        f"{name} {usage[name]}"
        for name in ("denied", "upstream_error", "timeout", "cancelled", "unknown", "started")
        if usage.get(name)
    )
    lines.append(f"  calls: {usage.get('total', 0)} (ok {usage.get('ok', 0)}{', ' + others if others else ''})")
    for gen in view.get("generations") or []:
        label = _GENERATION_LABELS.get(gen["outcome"], gen["outcome"])
        reason = f" [{gen['failure_reason']}]" if gen.get("failure_reason") else ""
        lines.append(f"  generation {gen['generation']}: {label}{reason}")
    if view.get("revoked_reason"):
        lines.append(f"  revoked: {view['revoked_reason']}")
    if view.get("reprovisionable"):
        lines.append(f"  reprovision available: agnes admin wallet access reprovision {view['access_id']}")
    return lines


@admin_wallet_access_app.command("list")
def access_list(
    status: str | None = typer.Option(
        None, "--status", help="provisioning, active, provisioning_failed, failed, expired or revoked"
    ),
    adapter: str | None = typer.Option(None, "--adapter", help="Access Adapter, e.g. apify"),
    user: str | None = typer.Option(None, "--user", help="Funding User id"),
    search: str | None = typer.Option(
        None, "--search", help="Only accesses whose service, buying agent or Funding User holds every word"
    ),
    limit: int = typer.Option(100, "--limit", min=1, max=500, help="Maximum accesses"),
    offset: int = typer.Option(0, "--offset", min=0, help="Accesses to skip"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List every Purchased Access with usage, generations and finance lock.

    Newest first."""
    filters = {"status": status, "adapter": adapter, "funding_user_id": user, "q": search}
    params: dict = {k: v for k, v in filters.items() if v is not None}
    params.update({"limit": limit, "offset": offset})
    resp = api_get(_ACCESS, params=params)
    if resp.status_code != 200:
        _access_fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body.get("accesses") or []
    if not rows:
        typer.echo("No Purchased Access.")
    for view in rows:
        for line in _finance_access_lines(view):
            typer.echo(line)
    if body.get("next_offset") is not None:
        typer.echo(f"more: rerun with --offset {body['next_offset']}")
    typer.echo("source: server")


@admin_wallet_access_app.command("usage")
def access_usage(
    group_by: AccessUsageGroupChoice = typer.Option(
        AccessUsageGroupChoice.user,
        "--group-by",
        help="Group calls by user, agent, group, access or tool",
    ),
    since: str | None = typer.Option(None, "--since", help="ISO-8601 timestamp"),
    until: str | None = typer.Option(None, "--until", help="ISO-8601 timestamp, exclusive"),
    csv_out: bool = typer.Option(False, "--csv", help="Print the CSV export"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Access Usage across every Purchased Access, counted per outcome."""
    params: dict = {"group_by": group_by}
    if since:
        params["since"] = since
    if until:
        params["until"] = until
    if csv_out:
        params["format"] = "csv"
    resp = api_get(f"{_ACCESS}/usage", params=params)
    if resp.status_code != 200:
        _access_fail(resp)
    if csv_out:
        typer.echo(resp.text, nl=False)
        return
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body.get("rows") or []
    if not rows:
        typer.echo("No usage.")
    for row in rows:
        typer.echo(
            f"{row['key'] or '-'}  total={row['total']}  ok={row['ok']}  denied={row['denied']}"
            f"  upstream_error={row['upstream_error']}  timeout={row['timeout']}  unknown={row['unknown']}"
        )
    if body.get("note"):
        typer.echo(f"note: {body['note']}")
    typer.echo("source: server")


@admin_wallet_access_app.command("revoke")
def access_revoke(
    access_id: str = typer.Argument(..., help="Purchased Access id"),
    reason: str = typer.Option(..., "--reason", help="Why the access is revoked"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Revoke a Purchased Access for good.

    Needs your interactive login or own full-surface personal access token."""
    if not yes:
        typer.confirm("Revoke this access for good? Nobody can call it again and it cannot be undone.", abort=True)
    resp = api_put(_access_path(access_id, "revocation"), json={"reason": reason})
    if resp.status_code != 200:
        _access_fail(resp)
    if as_json:
        typer.echo(json.dumps(resp.json(), indent=2))
        return
    typer.echo(f"Access {access_id} is {resp.json()['status']}.")


@admin_wallet_access_app.command("narrow")
def access_narrow(
    access_id: str = typer.Argument(..., help="Purchased Access id"),
    share: list[str] = typer.Option(
        [], "--share", help="Keep sharing with: everyone or group:<id> (repeatable); none means self only"
    ),
    reason: str = typer.Option(..., "--reason", help="Why the sharing is narrowed; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Narrow who may call a Purchased Access and lock it until finance unlocks it."""
    resp = api_put(_access_path(access_id, "sharing"), json={"sharing": list(share) or ["self"], "reason": reason})
    if resp.status_code != 200:
        _access_fail(resp)
    _echo_view(resp.json(), as_json)


@admin_wallet_access_app.command("unlock")
def access_unlock(
    access_id: str = typer.Argument(..., help="Purchased Access id"),
    reason: str = typer.Option(..., "--reason", help="Why the lock is lifted; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Lift finance's sharing lock so the access's managers may widen it again."""
    resp = api_delete(_access_path(access_id, "sharing-lock"), params={"reason": reason})
    if resp.status_code not in (200, 204):
        _access_fail(resp)
    if as_json:
        typer.echo(json.dumps({"access_id": access_id, "locked": False}, indent=2))
        return
    typer.echo(f"Sharing of access {access_id} unlocked.")


@admin_wallet_access_app.command("reprovision")
def access_reprovision(
    access_id: str = typer.Argument(..., help="Purchased Access id"),
    reason: str = typer.Option(..., "--reason", help="Why provisioning is re-run; kept in the audit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Re-run provisioning of a paid access whose newest generation failed.

    Moves no money."""
    resp = api_post(_access_path(access_id, "provisioning"), json={"reason": reason})
    if resp.status_code != 200:
        _access_fail(resp)
    _echo_view(resp.json(), as_json)


@admin_wallet_access_app.command("test")
def access_test(
    access_id: str = typer.Argument(..., help="Purchased Access id"),
    tool: str = typer.Argument(..., help="Tool to call, e.g. apify_search_actors"),
    args: str = typer.Option("{}", "--args", help="Tool arguments as a JSON object"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Make a test call to a read-only Purchased Access tool as finance.

    Recorded as Access Usage."""
    try:
        arguments = json.loads(args)
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):
        typer.echo("error: --args must be a JSON object", err=True)
        raise typer.Exit(2)
    resp = api_post(_access_path(access_id, "test-calls"), json={"tool": tool, "arguments": arguments})
    if resp.status_code != 200:
        _access_fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    truncated = "  (truncated)" if body["truncated"] else ""
    typer.echo(f"ok  access={body['access_id']}  usage={body['usage_id']}{truncated}")
    typer.echo(body["result"]["text"])


def _interval_text(seconds: object) -> str:
    if not isinstance(seconds, int) or seconds <= 0:
        return "unknown"
    if seconds % 3600 == 0:
        return f"{seconds // 3600}h"
    if seconds % 60 == 0:
        return f"{seconds // 60}m"
    return f"{seconds}s"


@admin_wallet_catalog_app.command("status")
def catalog_status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """How fresh the server's copy of the x402 discovery catalog is.

    Server-only: the catalog copy is server app-state, refreshed on a schedule and never pulled locally."""
    resp = api_get(f"{_API}/catalog")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"wallet switch:  {'on' if body.get('wallet_enabled') else 'off'}")
    typer.echo(f"last success:   {body.get('last_success_at') or 'never'}")
    typer.echo(f"last failure:   {body.get('last_failure_at') or 'never'}")
    if body.get("last_error"):
        typer.echo(f"last error:     {body['last_error']}")
    typer.echo(f"items:          {body.get('item_count', 0)}")
    typer.echo(f"refreshes:      every {_interval_text(body.get('refresh_interval_seconds'))}")
    typer.echo(f"freshness:      {'STALE' if body.get('stale') else 'fresh'}")
    if body.get("stale"):
        typer.echo("Queue a refresh with `agnes admin wallet catalog refresh`.")
    typer.echo("source: server")


@admin_wallet_catalog_app.command("refresh")
def catalog_refresh(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Queue a refresh of the server's x402 discovery catalog copy now.

    Server-only: the refresh runs as a server job; nothing is pulled locally."""
    resp = api_post(f"{_API}/catalog/refreshes")
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if body.get("deduped"):
        typer.echo(f"A catalog refresh is already queued (job {body.get('job_id')}).")
    else:
        typer.echo(f"Catalog refresh queued (job {body.get('job_id')}).")
    typer.echo("Check it with `agnes admin wallet catalog status`.")
