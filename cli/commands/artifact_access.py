from __future__ import annotations

import json

import typer

from cli.client import api_get, api_post

access_requests_app = typer.Typer(
    help="Handle requests from people who cannot open an artifact link.", no_args_is_help=True
)

_BASE = "/api/artifacts/access-requests"


def _artifact_mod():
    from cli.commands import artifact

    return artifact


def _resolve(ctx: typer.Context, value: str | None) -> str | None:
    return _artifact_mod()._resolve_ref(ctx, value)


def _fail(resp) -> None:
    _artifact_mod()._fail(resp)


def _line(row: dict) -> str:
    who = row.get("requester") or {}
    name = who.get("name") or who.get("email") or "unknown"
    email = f" <{who['email']}>" if who.get("email") and who.get("name") else ""
    when = str(row.get("created_at") or "")[:10]
    return f"[{row.get('id')}] {row.get('status')} — {name}{email} → {row.get('artifact_title') or row.get('artifact_id')} ({when})"


@access_requests_app.command("list")
def access_requests_list(
    artifact_id: str | None = typer.Argument(
        None,
        metavar="[ARTIFACT]",
        callback=_resolve,
        help="Artifact id, share id, or link (https://<reader host>/p/<share_id>); all your artifacts when omitted",
    ),
    status: str = typer.Option("pending", "--status", help="pending | approved | declined | resolved | cancelled"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List access requests for artifacts you own (Admins see every artifact's)."""
    params = {"status": status}
    if artifact_id:
        params["artifact_id"] = artifact_id
    resp = api_get(_BASE, params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("items") or []
    if not rows:
        typer.echo(f"No {status} access requests.")
    for row in rows:
        typer.echo(_line(row))
        if row.get("message"):
            typer.echo(f"    message: {row['message']}")
        _echo_outcome(row.get("data_outcome"))


def _echo_outcome(outcome: dict | None) -> None:
    if not outcome:
        return
    artifact = _artifact_mod()
    words = artifact._DATA_WORDS.get(str(outcome.get("data")), str(outcome.get("data")))
    typer.echo(f"    live data: {words}" + ("" if outcome.get("approvable") else "; approving is refused"))
    if not outcome.get("approvable"):
        typer.echo(f"    {artifact._APPROVAL_STEP}")
    else:
        artifact._echo_blockers(outcome.get("blockers") or [], "    ")


def _pending_outcome(request_id: str) -> dict | None:
    resp = api_get(_BASE, params={"status": "pending", "limit": 200})
    if resp.status_code != 200:
        return None
    rows = resp.json().get("items") or []
    return next((r.get("data_outcome") for r in rows if r.get("id") == request_id), None)


def _decide(request_id: str, verb: str, as_json: bool, role: str | None = None) -> None:
    body: dict[str, str] = {"decision": verb}
    if role:
        body["level"] = role
    outcome = _pending_outcome(request_id) if verb == "approve" else None
    resp = api_post(f"{_BASE}/{request_id}/decision", json=body)
    if resp.status_code != 200:
        if not as_json:
            _echo_outcome(outcome)
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    granted = f" as {body['granted_level']}" if body.get("granted_level") else ""
    typer.echo(f"Request {body.get('id')}: {body.get('status')}{granted}")
    _echo_outcome(outcome)


@access_requests_app.command("approve")
def access_requests_approve(
    request_id: str = typer.Argument(..., help="The request's id (from `artifact access-requests list`)"),
    role: str | None = typer.Option(
        None,
        "--role",
        help="reader (default) | commenter | editor; a role other than reader needs the artifact_quick_share switch",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Give the requester access, as Reader unless --role says otherwise.

    Other grants stay as they are.
    """
    _decide(request_id, "approve", as_json, role)


@access_requests_app.command("decline")
def access_requests_decline(
    request_id: str = typer.Argument(..., help="The request's id (from `artifact access-requests list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Decline the request. The requester gets one neutral notice."""
    _decide(request_id, "decline", as_json)
