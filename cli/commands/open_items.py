from __future__ import annotations

import json
from typing import Any

import typer
from typer.core import TyperGroup

from cli.client import api_get, api_post, error_detail
from cli.config import get_server_url
from cli.lib import open_items as cache_lib


class _OpenItemsGroup(TyperGroup):
    def parse_args(self, ctx: typer.Context, args: list[str]) -> list[str]:  # type: ignore[override]
        if not args or (args[0] not in self.commands and args[0] not in self.get_help_option_names(ctx)):
            args = ["list", *args]
        return super().parse_args(ctx, args)


open_items_app = typer.Typer(
    cls=_OpenItemsGroup,
    help=(
        "List what the company knowledge has not settled, for you to settle in Agnes.\n\n"
        "`agnes open-items [TOPIC]` is short for `agnes open-items list [TOPIC]`. Settling happens in the browser: "
        "each item carries a link. Server-only: open items are server app-state, never pulled locally, so there "
        "is no --scope."
    ),
)


def _base_url() -> str:
    return get_server_url().rstrip("/")


def _fail(resp: Any) -> None:
    if resp.status_code == 404:
        typer.echo("Error: open items are turned off on this Agnes server.", err=True)
    else:
        typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _close_cache() -> dict[str, Any] | None:
    account = cache_lib.current_account()
    if account is None:
        cache_lib.clear_cache()
        return None
    return cache_lib.write_fetched(None, weekly_left=0, account=account)


def refresh_cache() -> dict[str, Any] | None:
    account = cache_lib.current_account()
    if account is None:
        cache_lib.clear_cache()
        return None
    resp = api_get(cache_lib.LIST_PATH, params={"surface": "claude_code"}, timeout=10)
    if resp.status_code in cache_lib.CLOSED_STATUSES:
        return _close_cache()
    if resp.status_code != 200:
        return None
    body = resp.json()
    items = body.get("items") if isinstance(body, dict) else None
    weekly_left = body.get("weekly_left") if isinstance(body, dict) else 0
    return cache_lib.write_fetched(
        items if isinstance(items, list) else [],
        weekly_left=weekly_left if isinstance(weekly_left, int) else 0,
        account=account,
    )


@open_items_app.command("list")
def list_items(
    topic: str = typer.Argument("", help="Only items about this topic, for example ARR"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
) -> None:
    """List open items you can settle, with a link to settle each one."""
    resp = api_get(cache_lib.LIST_PATH, params={"topic": topic} if topic else {})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    base = _base_url()
    items = body.get("items") or []
    if as_json:
        for item in items:
            item["settle_url"] = cache_lib.settle_url(base, item.get("settle_path"))
        typer.echo(json.dumps({**body, "origin": "server"}, indent=2))
        return
    if not items:
        typer.echo(f"Nothing open{' about ' + topic if topic else ''}. Everything you can settle is settled.")
    for item in items:
        typer.echo(f"{cache_lib.kind_label(item.get('kind')):<26}  {item.get('subject', '')}")
        typer.echo(f"  {cache_lib.settle_url(base, item.get('settle_path'))}")
    typer.echo("source: server")


def _set_wanted(enabled: bool) -> None:
    resp = api_post(cache_lib.STOP_PATH, json={"enabled": enabled})
    if resp.status_code != 200:
        _fail(resp)
    try:
        refresh_cache()
    except Exception:  # noqa: BLE001
        pass


@open_items_app.command("off")
def turn_off() -> None:
    """Stop Agnes asking you to settle open items, in web chat and Claude Code."""
    _set_wanted(False)
    typer.echo("Agnes will not ask you to settle open items. Turn it back on with: agnes open-items on")


@open_items_app.command("on")
def turn_on() -> None:
    """Let Agnes ask you again to settle open items."""
    _set_wanted(True)
    typer.echo("Agnes may ask you to settle an open item again, at most a few times a week.")


@open_items_app.command("refresh")
def refresh() -> None:
    """Fetch the open items Claude Code may show you after an answer.

    Prints nothing when the feature is off on the server or you turned it off.
    """
    cache = refresh_cache()
    if cache is None:
        typer.echo("Error: could not fetch open items from the Agnes server.", err=True)
        raise typer.Exit(1)
    if cache.get("disabled") or not cache.get("items"):
        return
    typer.echo(f"{len(cache['items'])} open items cached for Claude Code.")


@open_items_app.command("shown", hidden=True)
def shown(
    item_id: str = typer.Argument(...),
    session: str = typer.Option(..., "--session"),
) -> None:
    """Record that Claude Code showed an open item in a session."""
    resp = api_post(cache_lib.SHOWN_PATH, json={"item_id": item_id, "session_id": session}, timeout=10)
    if resp.status_code in cache_lib.CLOSED_STATUSES:
        _close_cache()
    if resp.status_code != 200:
        raise typer.Exit(1)
    refresh_cache()
