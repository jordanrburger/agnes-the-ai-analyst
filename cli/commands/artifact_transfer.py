from __future__ import annotations

import json

import typer

from cli.client import api_get, api_post

transfer_app = typer.Typer(
    help="Hand an artifact to another person, or answer an offer made to you.", no_args_is_help=True
)

_ARTIFACT_BASE = "/api/artifacts"
_BASE = "/api/artifact-ownership-transfers"


def _artifact_mod():
    from cli.commands import artifact

    return artifact


def _resolve(ctx: typer.Context, value: str | None) -> str | None:
    return _artifact_mod()._resolve_ref(ctx, value)


def _fail(resp) -> None:
    _artifact_mod()._fail(resp)


def _who(person: dict | None) -> str:
    person = person or {}
    name, email = person.get("name"), person.get("email")
    if name and email:
        return f"{name} <{email}>"
    return str(name or email or person.get("id") or "unknown")


def _line(row: dict) -> str:
    when = str(row.get("created_at") or "")[:10]
    return (
        f"[{row.get('id')}] {row.get('status')} — {row.get('artifact_title') or row.get('artifact_id')}: "
        f"{_who(row.get('from_user'))} → {_who(row.get('to_user'))} ({when})"
    )


def _print(body: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(_line(body))


@transfer_app.command("offer")
def transfer_offer(
    artifact_id: str = typer.Argument(
        ...,
        metavar="ARTIFACT",
        callback=_resolve,
        help="Artifact id, share id, or link (https://<reader host>/p/<share_id>)",
    ),
    to: str = typer.Option(..., "--to", help="The new owner's email address or user id"),
    message: str = typer.Option("", "--message", help="A note for them, at most 1000 characters"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Offer an artifact you own to another person.

    Nothing changes until they accept, and you can cancel until then. When they
    accept you stay an Editor. They are sent the artifact's title, your name and
    your message by email and chat. Needs a signed-in person, not an agent.
    """
    target = to.strip()
    payload = {"message": message, "to_email" if "@" in target else "to_user_id": target}
    resp = api_post(f"{_ARTIFACT_BASE}/{artifact_id}/ownership-transfer", json=payload)
    if resp.status_code not in (200, 201):
        _fail(resp)
    _print(resp.json(), as_json)


def _answer(transfer_id: str, verb: str, as_json: bool) -> None:
    resp = api_post(f"{_BASE}/{transfer_id}/{verb}")
    if resp.status_code != 200:
        _fail(resp)
    _print(resp.json(), as_json)


@transfer_app.command("cancel")
def transfer_cancel(
    transfer_id: str = typer.Argument(..., help="The offer's id (from `artifact transfer list --outgoing`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Withdraw an offer you made; you stay the owner."""
    _answer(transfer_id, "cancel", as_json)


@transfer_app.command("accept")
def transfer_accept(
    transfer_id: str = typer.Argument(..., help="The offer's id (from `artifact transfer list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Accept an artifact offered to you and become its owner.

    You get the artifact as it is at the moment you accept; the previous owner
    becomes an Editor. The offer's title and message are written by someone
    else. If the live data would reach people its account does not cover, the
    offer stays open until the owner changes that.
    """
    _answer(transfer_id, "accept", as_json)


@transfer_app.command("decline")
def transfer_decline(
    transfer_id: str = typer.Argument(..., help="The offer's id (from `artifact transfer list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Decline an artifact offered to you; the owner is told."""
    _answer(transfer_id, "decline", as_json)


@transfer_app.command("list")
def transfer_list(
    incoming: bool = typer.Option(False, "--incoming", help="Offers made to you (the default)"),
    outgoing: bool = typer.Option(False, "--outgoing", help="Offers you made"),
    limit: int = typer.Option(50, "--limit", min=1, max=50, help="At most this many, newest first"),
    cursor: str = typer.Option("", "--cursor", help="The next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List your pending ownership offers.

    Server-only: offers are server records, never pulled locally.
    """
    if incoming and outgoing:
        typer.echo("Error: choose --incoming or --outgoing, not both", err=True)
        raise typer.Exit(2)
    direction = "outgoing" if outgoing else "incoming"
    resp = api_get(
        "/api/me/artifact-ownership-transfers",
        params={"direction": direction, "limit": limit, **({"cursor": cursor} if cursor else {})},
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo(f"No {direction} ownership offers.")
    for row in rows:
        typer.echo(_line(row))
        if row.get("message"):
            typer.echo(f"    message: {row['message']}")
    if body.get("has_more"):
        typer.echo(f"More offers exist: add --cursor {body.get('next_cursor')} to read the next page.")
    typer.echo("source: server")
