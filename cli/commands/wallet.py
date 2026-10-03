from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import typer

from cli.client import AgnesTransportError, api_delete, api_get, api_post, error_detail, error_detail_object

wallet_app = typer.Typer(help="Agent Wallet: spending mandates for your agents (experimental)", no_args_is_help=True)
mandate_app = typer.Typer(help="Spending Mandates you give an agent", no_args_is_help=True)
wallet_app.add_typer(mandate_app, name="mandate")

_API = "/api/v1/wallet"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _line(m: dict) -> str:
    return (
        f"{m['id']}  {m['status']:<8}  ${m['amount_usd']}  agent={m['agent_id']}  until={m['expires_at']}  {m['task']}"
    )


@mandate_app.command("create")
def mandate_create(
    agent: str = typer.Option(..., "--agent", help="Agent id the mandate authorizes"),
    amount: str = typer.Option(..., "--amount", help="Total USD the agent may spend, e.g. 5 or 0.25"),
    task: str = typer.Option(..., "--task", help="What the money is for"),
    expires_in_days: int = typer.Option(7, "--expires-in-days", min=1, help="Days until the mandate lapses"),
    period: str = typer.Option("none", "--period", help="none (one budget) or monthly (renews monthly)"),
    cap: str | None = typer.Option(None, "--cap", help="Per-purchase USD ceiling"),
    session: str | None = typer.Option(None, "--session", help="Limit the mandate to one of your chat sessions"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Create a Spending Mandate (needs your interactive login or own full-surface PAT)."""
    body = {
        "agent_id": agent,
        "session_id": session,
        "amount_usd": amount,
        "period": period,
        "task": task,
        "expires_at": (datetime.now(UTC) + timedelta(days=expires_in_days)).isoformat(),
        "per_purchase_cap_usd": cap,
    }
    resp = api_post(f"{_API}/mandates", json=body)
    if resp.status_code != 201:
        _fail(resp)
    created = resp.json()
    if as_json:
        typer.echo(json.dumps(created, indent=2))
        return
    typer.echo(f"Created {_line(created)}")


@mandate_app.command("list")
def mandate_list(
    all_users: bool = typer.Option(False, "--all", help="Every user's mandates (needs the Agent Wallet grant)"),
    agent: str | None = typer.Option(None, "--agent", help="Only this agent id"),
    status: str | None = typer.Option(None, "--status", help="active, revoked or expired"),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help="Maximum rows"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List your Spending Mandates, newest first."""
    params: dict = {"limit": limit}
    if all_users:
        params["all"] = "true"
    if agent:
        params["agent_id"] = agent
    if status:
        params["status"] = status
    resp = api_get(f"{_API}/mandates", params=params)
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No mandates.")
        return
    for row in rows:
        typer.echo(_line(row))


@mandate_app.command("revoke")
def mandate_revoke(mandate_id: str = typer.Argument(..., help="Mandate id")):
    """Revoke a Spending Mandate immediately."""
    resp = api_delete(f"{_API}/mandates/{mandate_id}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Revoked {mandate_id}.")


_BUY_HELP = """Buy from an x402 merchant through the Agent Wallet, within this agent's Spending Mandate.

For desktop coding agents (Claude Code and similar). The CLI must be signed in with the AGENT's PAT, not a
person's: mint one on the agent's page in /agents, then keep it in its own config directory so it never
replaces the person's login, e.g.

  export AGNES_CONFIG_DIR=~/.config/agnes-<agent>

  agnes auth import-token --server https://<host> --skip-verify

(--skip-verify because an agent PAT can only reach the wallet and agent routes, not the catalog the import
verifies against). The agent buys from the standing Spending Mandate its owner gave it
(`agnes wallet mandate create --agent <id> ...`); check it with `agnes wallet status`.

When to buy: only when the task needs data or a service that is behind a paywall and no free or already
granted source answers it. State the purpose and what you expect to receive; both are recorded and checked.

Quote first: run the same command with --quote. The merchant is asked once and its price, payee and
network are printed; nothing is reserved, signed or paid. If the merchant documents a free preview of the
answer, use it before buying. Then rerun without --quote to buy. Any call without --quote can pay, whatever
the URL looks like. Set --max-usd to the most the answer is worth; a higher price is refused, not paid.

Retrying: every purchase has an idempotency key, minted when you omit --idempotency-key and printed to
stderr as `idempotency key: <key>` before the request is sent. If the call fails or the answer is lost, rerun
with the SAME --idempotency-key; the stored result is returned and nothing is paid twice. Never re-buy with a
fresh key to retry.

Refusals print `refused: <code> — <detail>` and exit 2 (no_active_mandate, mandate_exhausted,
over_max_amount, merchant_blocked, wallet_disabled, ...): nothing was paid, do not retry the same purchase -
pick another path or ask the person. A lost connection exits 3: the outcome is unknown, so rerun with the
same --idempotency-key. Other errors exit 1. The summary goes to stderr, the merchant's
response body to stdout (--json prints the whole outcome instead)."""


def _headers(raw: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in raw:
        name, sep, value = item.partition(":")
        if not sep or not name.strip():
            typer.echo(f"Error: --header must be 'name: value', got {item!r}", err=True)
            raise typer.Exit(1)
        out[name.strip()] = value.strip()
    return out


def _payload(data: str | None, data_file: Path | None) -> str | None:
    if data is not None and data_file is not None:
        typer.echo("Error: use --data or --data-file, not both", err=True)
        raise typer.Exit(1)
    if data is not None:
        raw = data.encode()
    elif data_file is not None:
        raw = data_file.read_bytes()
    else:
        return None
    return base64.b64encode(raw).decode()


def _refusal(resp) -> tuple[str, str | None] | None:
    if resp.status_code != 402:
        return None
    try:
        body = resp.json()
    except ValueError:
        return None
    if not isinstance(body, dict) or not body.get("error"):
        return None
    return str(body["error"]), body.get("detail")


_AGENT_ONLY_HINT = (
    "Only an agent can buy with the Agent Wallet. Run this with an agent token (create one in the agent's Spending"
    " section on /agents) or ask the agent in chat."
)


def _refusal_code(resp) -> str | None:
    detail = error_detail_object(resp)
    return detail.get("code") if isinstance(detail, dict) else None


def _print_quote(quote: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(quote, indent=2))
        return
    merchant = (quote.get("merchant") or {}).get("origin") or "-"
    typer.echo(
        f"quote (not paid): ${quote.get('amount_usd')} merchant={merchant} pay_to={quote.get('pay_to')} "
        f"network={quote.get('network')} asset={quote.get('asset')} resource={quote.get('resource')}"
    )


@wallet_app.command("buy", help=_BUY_HELP)
def wallet_buy(
    url: str = typer.Argument(..., help="HTTPS URL of the paid resource"),
    max_usd: str = typer.Option(..., "--max-usd", help="Most you will pay in USD, e.g. 0.25"),
    purpose: str = typer.Option(..., "--purpose", help="Why the task needs this purchase"),
    expect: str = typer.Option(..., "--expect", help="What the merchant should deliver"),
    method: str = typer.Option("GET", "--method", help="HTTP method"),
    data: str | None = typer.Option(None, "--data", help="Request body as text"),
    data_file: Path | None = typer.Option(None, "--data-file", exists=True, dir_okay=False, help="Request body file"),
    header: list[str] = typer.Option([], "--header", help="Request header 'name: value' (repeatable)"),
    idempotency_key: str | None = typer.Option(
        None, "--idempotency-key", help="Reuse to retry without paying twice; minted when omitted"
    ),
    quote: bool = typer.Option(False, "--quote", help="Show the merchant's price and terms without paying"),
    as_json: bool = typer.Option(False, "--json", help="Print the whole outcome as JSON"),
):
    key = idempotency_key or str(uuid.uuid4())
    body = {
        "url": url,
        "method": method.upper(),
        "body_base64": _payload(data, data_file),
        "headers": _headers(header),
        "max_amount_usd": max_usd,
        "purpose": purpose,
        "expected_deliverable": expect,
        "idempotency_key": key,
        "quote_only": quote,
    }
    typer.echo(f"idempotency key: {key}", err=True)
    try:
        resp = api_post(f"{_API}/purchases", json=body, timeout=180.0)
    except AgnesTransportError as exc:
        typer.echo(f"Error: {exc.user_message}", err=True)
        typer.echo(f"outcome unknown — retry with --idempotency-key {key} so the purchase is not paid twice", err=True)
        raise typer.Exit(3) from None
    refusal = _refusal(resp)
    if refusal is not None:
        code, detail = refusal
        if as_json:
            typer.echo(json.dumps({"error": code, "detail": detail, "idempotency_key": key}, indent=2))
        typer.echo(f"refused: {code} — {detail}" if detail else f"refused: {code}", err=True)
        raise typer.Exit(2)
    if resp.status_code != 200:
        typer.echo(f"Error ({resp.status_code}): {error_detail(resp)} (idempotency key {key})", err=True)
        if _refusal_code(resp) == "wallet_requires_agent":
            typer.echo(_AGENT_ONLY_HINT, err=True)
        raise typer.Exit(1)
    outcome = resp.json()
    if outcome.get("quoted"):
        _print_quote(outcome, as_json)
        return
    if as_json:
        typer.echo(json.dumps({**outcome, "idempotency_key": key}, indent=2))
    else:
        merchant = (outcome.get("merchant") or {}).get("origin") or "-"
        typer.echo(
            f"paid={outcome.get('paid')} delivered={outcome.get('delivered')} "
            f"amount=${outcome.get('amount_usd') or '0'} merchant={merchant} state={outcome.get('state') or '-'} "
            f"status={outcome.get('status')} idempotency_key={key}"
            + (" (body truncated)" if outcome.get("truncated") else ""),
            err=True,
        )
        if outcome.get("refusal"):
            typer.echo(f"not re-sent: {outcome['refusal']}", err=True)
        if outcome.get("body_base64"):
            typer.echo(base64.b64decode(outcome["body_base64"]), nl=False)
    if not outcome.get("delivered"):
        raise typer.Exit(1)


@wallet_app.command("status")
def wallet_status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """This agent's Spending Mandate: task, remaining and outstanding USD, recent purchases (agent PAT)."""
    resp = api_get(f"{_API}/status")
    if resp.status_code != 200:
        _fail(resp)
    status = resp.json()
    if as_json:
        typer.echo(json.dumps(status, indent=2))
        return
    if not status.get("mandate_id"):
        typer.echo("No active Spending Mandate.")
    else:
        typer.echo(f"Mandate {status['mandate_id']}: {status.get('task')}")
    typer.echo(f"Remaining ${status.get('remaining_usd')}  outstanding ${status.get('outstanding_usd')}")
    for p in status.get("recent") or []:
        typer.echo(f"{p['purchase_id']}  {p['state']:<8}  ${p['amount_usd']}  {p['reserved_at']}  {p['url']}")


@wallet_app.command("discover")
def wallet_discover(
    query: str = typer.Argument("", help="Words that must all appear in the service's description or URL"),
    max_usd: str | None = typer.Option(None, "--max-usd", help="Highest price per call in USD, e.g. 0.05"),
    limit: int = typer.Option(20, "--limit", min=1, max=100, help="Maximum services"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Find x402 services the Agent Wallet can pay, cheapest first.

    Server-only: searches the server's copy of the public x402 discovery catalog (refreshed on a schedule, never pulled
    locally), so results can lag the live catalog; the output states when the copy was last refreshed.

    A listing is not an endorsement: quote a service with `agnes wallet buy --quote` before buying it."""
    params: dict = {"query": query}
    if max_usd:
        params["max_price_usd"] = max_usd
    params["limit"] = limit
    resp = api_get(f"{_API}/services", params=params)
    if resp.status_code != 200:
        _fail(resp)
    found = resp.json()
    if as_json:
        typer.echo(json.dumps(found, indent=2))
        return
    services = found.get("services") or []
    synced = found.get("catalog_synced_at") or "never"
    if not services:
        typer.echo(f"No services found on {found.get('network')} (server catalog snapshot, refreshed {synced}).")
        typer.echo("source: server")
        return
    typer.echo(f"Server catalog snapshot on {found.get('network')}, last refreshed {synced}.")
    for s in services:
        typer.echo(f"${s['price_usd']:<10}  {s['method']:<6}  {s['resource']}  pay to {s.get('pay_to') or '-'}  {s.get('description') or ''}")
    typer.echo("Listed services are not an endorsement; quote one with `agnes wallet buy --quote` before buying.")
    typer.echo("source: server")
