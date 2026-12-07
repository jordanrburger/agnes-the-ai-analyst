from __future__ import annotations

import json

import typer

from cli.client import api_get, api_post

transfer_app = typer.Typer(help="Hand an app to another person, or answer an offer made to you.", no_args_is_help=True)

_BASE = "/api/data-app-ownership-offers"


def _fail(resp) -> None:
    from cli.commands import data_apps

    data_apps._fail(resp)


def _clean(value: object) -> str:
    return "".join(ch if ch.isprintable() else " " for ch in str(value))


def _who(person: dict | None) -> str:
    person = person or {}
    name, email = _clean(person.get("name") or ""), _clean(person.get("email") or "")
    if name and email:
        return f"{name} <{email}>"
    return name or email or _clean(person.get("id") or "unknown")


def _line(row: dict) -> str:
    when = str(row.get("created_at") or "")[:10]
    return (
        f"[{_clean(row.get('id'))}] {_clean(row.get('status'))} — {_clean(row.get('app_name') or row.get('app_slug'))}: "
        f"{_who(row.get('from_user'))} → {_who(row.get('to_user'))} ({when})"
    )


def _print(body: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(_line(body))
    if body.get("status") == "accepted" and body.get("redeployed") is not None:
        if body.get("redeployed"):
            typer.echo("The app was redeployed for you.")
        elif body.get("redeploy_required"):
            typer.echo("The app needs a redeploy before it runs again: deploy it, or ask someone who may.")


@transfer_app.command("offer")
def transfer_offer(
    slug: str = typer.Argument(..., help="The app's slug"),
    to: str = typer.Option(..., "--to", help="The new owner's email address or user id"),
    message: str = typer.Option("", "--message", help="A note for them, at most 1000 characters"),
    keep_as_collaborator: bool = typer.Option(
        True, "--keep-as-collaborator/--no-keep-as-collaborator", help="Stay on as a collaborator after they accept"
    ),
    confirm_owner_data_access: bool = typer.Option(
        False,
        "--confirm-owner-data-access",
        help="Needed while the app reads data with its owner's access: it will read what the new owner can reach",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Offer an app you own to another person.

    Nothing changes until they accept, and you can cancel until then. On accept
    the app's credentials are replaced and it is redeployed when the new owner
    may deploy apps. Needs a signed-in person, not an agent.
    """
    target = to.strip()
    payload = {
        "message": message,
        "keep_as_collaborator": keep_as_collaborator,
        "confirm_owner_data_access": confirm_owner_data_access,
        "to_email" if "@" in target else "to_user_id": target,
    }
    resp = api_post(f"/api/data-apps/{slug}/ownership-offers", json=payload)
    if resp.status_code not in (200, 201):
        _fail(resp)
    _print(resp.json(), as_json)


def _answer(offer_id: str, verb: str, as_json: bool, json_body: dict | None = None) -> None:
    from cli.commands import data_apps

    url = f"{_BASE}/{offer_id}/{verb}"
    timeout = data_apps._DEPLOY_REQUEST_TIMEOUT_S
    resp = api_post(url, json=json_body, timeout=timeout) if json_body else api_post(url, timeout=timeout)
    if resp.status_code != 200:
        _fail(resp)
    _print(resp.json(), as_json)


@transfer_app.command("cancel")
def transfer_cancel(
    offer_id: str = typer.Argument(..., help="The offer's id (from `app transfer list --outgoing`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Withdraw an offer you made; you stay the owner."""
    _answer(offer_id, "cancel", as_json)


@transfer_app.command("accept")
def transfer_accept(
    offer_id: str = typer.Argument(..., help="The offer's id (from `app transfer list`)"),
    confirm_owner_data_access: bool = typer.Option(
        False,
        "--confirm-owner-data-access",
        help="Needed while the app reads data with its owner's access: it will read what you can reach",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Accept an app offered to you and become its owner.

    The previous owner's credentials are revoked and the app is redeployed when
    you may deploy apps. The offer's name and message are written by someone else.
    """
    _answer(offer_id, "accept", as_json, {"confirm_owner_data_access": confirm_owner_data_access})


@transfer_app.command("decline")
def transfer_decline(
    offer_id: str = typer.Argument(..., help="The offer's id (from `app transfer list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Decline an app offered to you; the owner is told."""
    _answer(offer_id, "decline", as_json)


@transfer_app.command("list")
def transfer_list(
    incoming: bool = typer.Option(False, "--incoming", help="Offers made to you (the default)"),
    outgoing: bool = typer.Option(False, "--outgoing", help="Offers you made"),
    limit: int = typer.Option(50, "--limit", min=1, max=50, help="At most this many, newest first"),
    cursor: str = typer.Option("", "--cursor", help="The next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List your pending app ownership offers.

    Server-only: offers are server records, never pulled locally.
    """
    if incoming and outgoing:
        typer.echo("Error: choose --incoming or --outgoing, not both", err=True)
        raise typer.Exit(2)
    direction = "outgoing" if outgoing else "incoming"
    resp = api_get(_BASE, params={"direction": direction, "limit": limit, **({"cursor": cursor} if cursor else {})})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo(f"No {direction} app ownership offers.")
    for row in rows:
        typer.echo(_line(row))
        if row.get("message"):
            typer.echo(f"    message: {_clean(row['message'])}")
    if body.get("has_more"):
        typer.echo(f"More offers exist: add --cursor {body.get('next_cursor')} to read the next page.")
    typer.echo("source: server")
