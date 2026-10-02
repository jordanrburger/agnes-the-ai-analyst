from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import typer

from cli.client import api_delete, api_get, api_post, error_detail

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
