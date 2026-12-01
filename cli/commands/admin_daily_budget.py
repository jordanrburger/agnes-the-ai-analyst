from __future__ import annotations

import json
import math
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_put
from cli.error_render import render_error

admin_daily_budget_app = typer.Typer(
    help="Show one person's daily AI budget or give them extra for today.",
    no_args_is_help=True,
)


def _fail(resp) -> None:
    if resp.status_code == 501:
        typer.echo(
            "This command needs the Postgres app-state backend — this instance still runs the frozen DuckDB backend.",
            err=True,
        )
        raise typer.Exit(1)
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = resp.text
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


def _user_id(ref: str) -> str:
    if "@" not in ref:
        return ref
    resp = api_get("/api/users", params={"search": ref})
    if resp.status_code != 200:
        _fail(resp)
    for row in resp.json():
        if str(row.get("email") or "").lower() == ref.lower():
            return str(row["id"])
    typer.echo(f"No person with the email {ref}. Check the address with `agnes admin list-users`.", err=True)
    raise typer.Exit(1)


def _path(ref: str) -> str:
    return f"/api/admin/users/{quote(_user_id(ref), safe='')}/daily-budget"


def _money(value: float | None) -> str:
    return "unknown" if value is None else f"${value:,.2f}"


def _print(ref: str, data: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps({**data, "origin": "server"}, indent=2))
        return
    if not data["daily_cap_usd"]:
        typer.echo(
            f"{ref}: this instance sets no daily AI budget per person; spent today {_money(data['spent_today_usd'])}."
        )
        typer.echo("source: server")
        return
    typer.echo(
        f"{ref}: {_money(data['effective_cap_usd'])} today (UTC {data['day']}), "
        f"spent {_money(data['spent_today_usd'])}."
    )
    topup = data.get("topup")
    if topup:
        by = topup.get("granted_by_email") or "an admin"
        reason = f" — {topup['reason']}" if topup.get("reason") else ""
        typer.echo(
            f"  Daily budget {_money(data['daily_cap_usd'])} + extra {_money(topup['amount_usd'])} from {by}{reason}."
        )
        typer.echo(f"  The extra budget ends at {data['resets_at']}.")
    else:
        typer.echo(f"  Daily budget {_money(data['daily_cap_usd'])}, no extra budget today.")
    typer.echo("source: server")


@admin_daily_budget_app.command("show")
def show(
    user: str = typer.Argument(..., help="The person's email or user id"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show one person's AI budget for today and what they have spent.

    Agent runs they start count toward the same budget. Budgets and spend live
    only on the server and are never pulled to this computer, so this always
    reads the server.
    """
    resp = api_get(_path(user))
    if resp.status_code != 200:
        _fail(resp)
    _print(user, resp.json(), as_json)


@admin_daily_budget_app.command("set")
def set_topup(
    user: str = typer.Argument(..., help="The person's email or user id"),
    amount: float = typer.Argument(..., help="Extra US dollars for the rest of today (UTC)"),
    reason: str | None = typer.Option(None, "--reason", help="Why they need it, shown to other admins"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Give one person extra AI budget for the rest of today.

    The amount replaces extra budget already given today. It applies to their next
    message without a restart and ends at midnight UTC.
    """
    if not math.isfinite(amount):
        typer.echo("The amount must be a finite number.", err=True)
        raise typer.Exit(2)
    if amount <= 0:
        typer.echo("The amount must be more than 0; use `clear` to remove today's extra budget.", err=True)
        raise typer.Exit(2)
    resp = api_put(_path(user), json={"amount_usd": amount, "reason": reason})
    if resp.status_code != 200:
        _fail(resp)
    _print(user, resp.json(), as_json)


@admin_daily_budget_app.command("clear")
def clear(
    user: str = typer.Argument(..., help="The person's email or user id"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Remove the extra AI budget given to one person for today."""
    path = _path(user)
    resp = api_delete(path)
    if resp.status_code != 204:
        _fail(resp)
    resp = api_get(path)
    if resp.status_code != 200:
        _fail(resp)
    _print(user, resp.json(), as_json)
