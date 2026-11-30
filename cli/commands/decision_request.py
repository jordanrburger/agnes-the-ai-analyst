import json as json_lib
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.client import api_delete, api_get, api_patch, api_post, error_detail, error_detail_object
from cli.query_hints import decision_request_not_found_hint

decision_request_app = typer.Typer(help="Ask for, confirm, vote on and answer requests for a company decision")


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    code = detail.get("code") if isinstance(detail, dict) else None
    if resp.status_code == 404 and code == "feature_disabled":
        typer.echo("Error: the company decision log is turned off on this instance.", err=True)
    elif resp.status_code == 404:
        typer.echo(decision_request_not_found_hint(), err=True)
    else:
        typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _print(data: Any) -> None:
    typer.echo(json_lib.dumps(data, indent=2, default=str))


def _path(request_id: str, suffix: str = "") -> str:
    return f"/api/decision-requests/{encode_segment(request_id)}{suffix}"


def _line(row: dict) -> str:
    owner = "  [no decision owner for this domain]" if row.get("unowned") and row["status"] == "open" else ""
    decided = f"  -> {row['decision']['id']} {row['decision']['title']}" if row.get("decision") else ""
    return f"{row['id']}  [{row['status']}]  {row['question']}  ({row['votes']} votes){owner}{decided}"


def _show(row: dict, as_json: bool) -> None:
    if as_json:
        _print(row)
        return
    typer.echo(_line(row))
    if row.get("context"):
        typer.echo(f"  context: {row['context']}")
    for reading in row.get("readings") or []:
        typer.echo(f"  - {reading.get('label')}: {reading.get('statement')}")
    if row.get("pending_decision_id"):
        typer.echo(f"  waiting for its decider to confirm {row['pending_decision_id']}")
    if row.get("close_note"):
        typer.echo(f"  note: {row['close_note']}")


def _done(resp, as_json: bool, expected: int = 200) -> dict:
    if resp.status_code != expected:
        _fail(resp)
    return resp.json()


@decision_request_app.command("list")
def list_requests(
    search: str = typer.Argument("", help="Keep requests where every word of this text appears, in any order, in the question (case-insensitive)"),
    scope: str = typer.Option(
        "mine", "--scope", help="mine (default: filed or voted on), routed (domains you decide for) or all (admins)"
    ),
    status: str = typer.Option(
        "",
        "--status",
        help="open, draft, decided, declined, withdrawn or all (default: open and drafts for mine, open otherwise)",
    ),
    domain: str = typer.Option("", "--domain", help="Only this memory domain id"),
    limit: int = typer.Option(50, "--limit", help="Page size, 1-200"),
    offset: int = typer.Option(0, "--offset", help="Skip this many requests"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """List decision requests you can see."""
    params = {
        "scope": scope,
        **({"status": status} if status else {}),
        "limit": limit,
        "offset": offset,
        **({"domain_id": domain} if domain else {}),
        **({"q": search} if search else {}),
    }
    data = _done(api_get("/api/decision-requests", params=params), as_json)
    if as_json:
        _print(data)
        return
    if not data["items"]:
        typer.echo("No decision requests match. Try --status all or --scope routed, or drop the search term.")
    for row in data["items"]:
        typer.echo(_line(row))
    if data.get("has_more"):
        typer.echo(f"More requests exist; use --offset {offset + len(data['items'])}.")


@decision_request_app.command("show")
def show_request(
    request_id: str = typer.Argument(..., help="The request id (drq_...)"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Show one decision request."""
    _show(_done(api_get(_path(request_id)), as_json), as_json)


@decision_request_app.command("file")
def file_request(
    question: str = typer.Argument("", help="The decision needed, as one question"),
    context: str = typer.Option("", "--context", help="What is at stake and where it came up"),
    domain: str = typer.Option("", "--domain", help="The memory domain it belongs to"),
    open_question: str = typer.Option("", "--open-question", help="File it from this Open Knowledge Question (admins)"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Ask for a company decision. An open request for the same question gets your vote instead."""
    body: dict[str, Any] = {}
    if question:
        body["question"] = question
    if context:
        body["context"] = context
    if domain:
        body["domain_id"] = domain
    if open_question:
        body["open_question_id"] = open_question
    data = _done(api_post("/api/decision-requests", json=body), as_json, expected=201)
    if as_json:
        _print(data)
        return
    messages = {
        "created": "Filed",
        "voted": "An open request already asks this; your vote was added",
        "already_voted": "You already asked for this decision",
        "drafted": "Drafted; confirm it with agnes decision-request confirm",
    }
    typer.echo(f"{messages[data['outcome']]}: {_line(data['request'])}")


@decision_request_app.command("confirm")
def confirm_request(
    request_id: str = typer.Argument(..., help="The draft's id"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Confirm a decision request your agent drafted, so it reaches the people who decide."""
    data = _done(api_post(_path(request_id, "/confirmation")), as_json)
    if as_json:
        _print(data)
        return
    prefix = "Added your vote to an open request" if data["outcome"] == "voted" else "Opened"
    typer.echo(f"{prefix}: {_line(data['request'])}")


@decision_request_app.command("discard")
def discard_request(
    request_id: str = typer.Argument(..., help="The draft's id"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Discard a decision request your agent drafted."""
    resp = api_delete(_path(request_id))
    if resp.status_code != 204:
        _fail(resp)
    if as_json:
        _print({"discarded": request_id})
        return
    typer.echo(f"Discarded draft {request_id}.")


@decision_request_app.command("vote")
def vote_request(
    request_id: str = typer.Argument(..., help="The request id"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Add your vote to an open decision request."""
    _show(_done(api_post(_path(request_id, "/votes")), as_json), as_json)


@decision_request_app.command("move")
def move_request(
    request_id: str = typer.Argument(..., help="The request id"),
    domain: str = typer.Option(..., "--domain", help="The memory domain it belongs to instead"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Move an open request to another domain (owners of both domains, or admins).

    A request about a memory conflict follows the domains of its items and cannot move.
    """
    _show(_done(api_patch(_path(request_id), json={"domain_id": domain}), as_json), as_json)


@decision_request_app.command("decide")
def decide_request(
    request_id: str = typer.Argument(..., help="The request id"),
    title: str = typer.Option(
        "", "--title", help="Title of the new decision (with --keep, the subject is used when left out)"
    ),
    statement: str = typer.Option(
        "", "--statement", help="What was decided (with --keep, the chosen statement is used when left out)"
    ),
    rationale: str = typer.Option("", "--rationale", help="Why"),
    decided_by: str = typer.Option("", "--decided-by", help="User id of the decider, when it is not you"),
    link: str = typer.Option("", "--link", help="Answer with this existing active decision instead"),
    keep: str = typer.Option(
        "",
        "--keep",
        help="For a contradiction in the Brain: new (the new statement replaces it) or current (the Brain keeps it)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Answer a request with a new company decision, or link an existing one with --link."""
    if keep and keep not in ("new", "current"):
        raise typer.BadParameter("use new or current", param_hint="--keep")
    if link:
        body: dict[str, Any] = {"link_decision_id": link}
    else:
        body = {"title": title} if title else {}
        if statement:
            body["statement"] = statement
        if rationale:
            body["rationale"] = rationale
        if decided_by:
            body["decided_by_user_id"] = decided_by
    if keep:
        body["memory_conflict_choice"] = keep
    data = _done(api_post(_path(request_id, "/decision"), json=body), as_json)
    if as_json:
        _print(data)
        return
    if data["decision_status"] == "pending":
        typer.echo(f"Recorded {data['decision_id']}; the request closes when its decider confirms it.")
    else:
        typer.echo(f"Decided: {_line(data['request'])}")


@decision_request_app.command("decline")
def decline_request(
    request_id: str = typer.Argument(..., help="The request id"),
    note: str = typer.Option(..., "--note", help='Why, for example "no decision needed" or "not ours"'),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Close a request without a decision."""
    _show(_done(api_post(_path(request_id, "/declination"), json={"note": note}), as_json), as_json)


@decision_request_app.command("withdraw")
def withdraw_request(
    request_id: str = typer.Argument(..., help="The request id"),
    note: str = typer.Option(..., "--note", help="Why"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Withdraw a request you filed (admins: any request)."""
    _show(_done(api_post(_path(request_id, "/withdrawal"), json={"note": note}), as_json), as_json)
