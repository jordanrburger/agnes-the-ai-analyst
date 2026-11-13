from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import typer

from cli.client import api_delete, api_get, api_patch, api_post

guests_app = typer.Typer(
    help="Invite people outside your organization to one artifact as guests, and manage them.",
    no_args_is_help=True,
)

_ROLES = {"reader": "read", "commenter": "contribute", "read": "read", "contribute": "contribute"}
_ROLE_WORD = {"read": "Reader", "contribute": "Commenter"}


def _artifact_mod():
    from cli.commands import artifact

    return artifact


def _resolve(ctx: typer.Context, value: str) -> str:
    return _artifact_mod()._resolve_ref(ctx, value)


def _fail(resp) -> None:
    _artifact_mod()._fail(resp)


_ARTIFACT = typer.Argument(
    ...,
    metavar="ARTIFACT",
    callback=_resolve,
    help="Artifact id, share id, or link (https://<reader host>/p/<share_id>)",
)
_GUEST = typer.Argument(..., metavar="GUEST", help="The guest's id or email (from `artifact guests list`)")


def _base(artifact_id: str) -> str:
    return f"/api/artifacts/{artifact_id}/guests"


def _role(value: str) -> str:
    role = _ROLES.get(value.strip().lower())
    if role is None:
        typer.echo("[err] --role is reader or commenter", err=True)
        raise typer.Exit(2)
    return role


def _until(days: int | None, until: str | None) -> str | None:
    if days is not None and until is not None:
        typer.echo("[err] give --days or --until, not both", err=True)
        raise typer.Exit(2)
    if days is not None:
        return (datetime.now(UTC) + timedelta(days=days)).isoformat()
    if until is not None:
        try:
            moment = datetime.fromisoformat(until)
        except ValueError:
            typer.echo("[err] --until is a date or time such as 2026-12-31 or 2026-12-31T17:00", err=True)
            raise typer.Exit(2) from None
        return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).isoformat()
    return None


def _list(artifact_id: str) -> dict:
    resp = api_get(_base(artifact_id))
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _guest_id(artifact_id: str, ref: str) -> str:
    if ref.startswith("agu_"):
        return ref
    wanted = ref.strip().lower()
    for row in _list(artifact_id).get("guests") or []:
        if str(row.get("email") or "").lower() == wanted:
            return str(row["id"])
    typer.echo(f"[err] no guest {ref!r} on this artifact; see `agnes artifact guests list`", err=True)
    raise typer.Exit(1)


def _line(row: dict) -> str:
    role = _ROLE_WORD.get(str(row.get("role")), str(row.get("role")))
    until = str(row.get("expires_at") or "")[:10]
    seen = str(row.get("last_sign_in_at") or "")[:10] or "never"
    return (
        f"[{row.get('id')}] {row.get('name')} <{row.get('email')}> — {role}, {row.get('status')}, "
        f"until {until}, last sign-in {seen}"
    )


def _show(row: dict, as_json: bool, verb: str) -> None:
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"{verb}: {_line(row)}")


@guests_app.command("list")
def guests_list(artifact_id: str = _ARTIFACT, as_json: bool = typer.Option(False, "--json")):
    """List the guests invited to an artifact, with role, status and expiry. Editor or above."""
    body = _list(artifact_id)
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("guests") or []
    if not rows:
        typer.echo("No guests on this artifact yet. Invite one with `agnes artifact guests invite`.")
    for row in rows:
        typer.echo(_line(row))
    refusal = body.get("invite_unavailable")
    if refusal:
        typer.echo(f"Inviting is unavailable: {refusal.get('message')}")


@guests_app.command("invite")
def guests_invite(
    artifact_id: str = _ARTIFACT,
    email: str = typer.Argument(..., help="The guest's email address"),
    name: str = typer.Option(..., "--name", help="How the guest is shown to others"),
    role: str = typer.Option("reader", "--role", help="reader (default) | commenter"),
    days: int | None = typer.Option(None, "--days", min=1, max=365, help="Access lasts this many days (default 30)"),
    until: str | None = typer.Option(None, "--until", help="Access lasts until this date or time (UTC if no zone)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Invite a person outside your organization to this artifact by email. Editor or above.

    They get an email saying who invited them, which artifact and until when, with a link to the sign-in page,
    where they ask for a one-time code. Their reads are recorded. Inviting an address again renews it."""
    body: dict = {"email": email, "name": name, "role": _role(role)}
    expires = _until(days, until)
    if expires is not None:
        body["expires_at"] = expires
    resp = api_post(_base(artifact_id), json=body)
    if resp.status_code != 201:
        _fail(resp)
    _show(resp.json(), as_json, "Invited")


@guests_app.command("role")
def guests_role(
    artifact_id: str = _ARTIFACT,
    guest: str = _GUEST,
    role: str = typer.Argument(..., help="reader | commenter"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change a guest's role. Their open sessions end; they sign in again. Editor or above."""
    guest_id = _guest_id(artifact_id, guest)
    resp = api_patch(f"{_base(artifact_id)}/{guest_id}", json={"role": _role(role)})
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json, "Changed")


@guests_app.command("extend")
def guests_extend(
    artifact_id: str = _ARTIFACT,
    guest: str = _GUEST,
    days: int | None = typer.Option(None, "--days", min=1, max=365, help="Access lasts this many days from now"),
    until: str | None = typer.Option(None, "--until", help="Access lasts until this date or time (UTC if no zone)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set when a guest's access ends (at most 365 days ahead). Editor or above."""
    expires = _until(days, until)
    if expires is None:
        typer.echo("[err] give --days or --until", err=True)
        raise typer.Exit(2)
    guest_id = _guest_id(artifact_id, guest)
    resp = api_patch(f"{_base(artifact_id)}/{guest_id}", json={"expires_at": expires})
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json, "Extended")


@guests_app.command("remove")
def guests_remove(
    artifact_id: str = _ARTIFACT,
    guest: str = _GUEST,
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask first"),
):
    """Remove a guest. Their sessions end at once; their comments stay. Editor or above."""
    guest_id = _guest_id(artifact_id, guest)
    if not yes:
        typer.confirm(f"Remove guest {guest}? Their access ends at once.", abort=True)
    resp = api_delete(f"{_base(artifact_id)}/{guest_id}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Removed guest {guest}. Their access has ended.")
