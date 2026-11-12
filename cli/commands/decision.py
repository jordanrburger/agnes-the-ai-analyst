import json as json_lib
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.client import api_get, api_patch, api_post, error_detail, error_detail_object
from cli.query_hints import decision_not_found_hint

decision_app = typer.Typer(help="Record and read the company's binding decisions")


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    code = detail.get("code") if isinstance(detail, dict) else None
    if resp.status_code == 404 and code == "feature_disabled":
        typer.echo("Error: the company decision log is turned off on this instance.", err=True)
    elif resp.status_code == 404:
        typer.echo(decision_not_found_hint(), err=True)
    else:
        typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _print(data: Any) -> None:
    typer.echo(json_lib.dumps(data, indent=2, default=str))


def _show(row: dict, as_json: bool) -> None:
    if as_json:
        _print(row)
        return
    binding = "binding" if row["binding"] else f"NOT BINDING ({row['status']})"
    typer.echo(f"{row['id']}  {row['title']}  [{binding}]")
    typer.echo(f"  {row['statement']}")
    typer.echo(f"  decided by {row['decided_by_name']} on {str(row['decided_at'])[:10]}")


def _body(title, statement, rationale, domain, decided_by, review_by) -> dict:
    body = {"title": title, "statement": statement}
    if domain:
        body["domain_id"] = domain
    if rationale:
        body["rationale"] = rationale
    if decided_by:
        body["decided_by_user_id"] = decided_by
    if review_by:
        body["review_by"] = review_by
    return body


@decision_app.command("list")
def list_decisions(
    search: str = typer.Argument(
        "",
        help="Keep decisions where every word of this text appears, in any order, in the title or statement (case-insensitive)",
    ),
    status: str = typer.Option(
        "active", "--status", help="active (default), pending, superseded, retired, rejected or all"
    ),
    domain: str = typer.Option("", "--domain", help="Only this memory domain id"),
    limit: int = typer.Option(50, "--limit", help="Page size, 1-200"),
    offset: int = typer.Option(0, "--offset", help="Skip this many decisions"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """List company decisions you can see."""
    params = {
        "status": status,
        "limit": limit,
        "offset": offset,
        **({"q": search} if search else {}),
        **({"domain_id": domain} if domain else {}),
    }
    resp = api_get("/api/decisions", params=params)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        _print(data)
        return
    if not data["items"]:
        typer.echo("No decisions match. Try --status all, or drop the search term.")
    for row in data["items"]:
        _show(row, False)
    if data.get("has_more"):
        next_offset = offset + len(data["items"])
        typer.echo(f"More decisions exist; use --offset {next_offset} or narrow the search.")


@decision_app.command("show")
def show(decision_id: str, as_json: bool = typer.Option(False, "--json", help="Print JSON")):
    """Show one company decision."""
    resp = api_get(f"/api/decisions/{encode_segment(decision_id)}")
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("record")
def record(
    title: str = typer.Option(..., "--title"),
    statement: str = typer.Option(..., "--statement", help="What was decided, phrased so an agent can follow it"),
    domain: str = typer.Option(None, "--domain", help="Memory domain id; omit for organization-wide (admins only)"),
    rationale: str = typer.Option(None, "--rationale"),
    decided_by: str = typer.Option(
        None, "--decided-by", help="User id of the decider when it is not you; stays pending until they confirm"
    ),
    review_by: str = typer.Option(None, "--review-by", help="Review date, YYYY-MM-DD"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Record a company decision."""
    resp = api_post("/api/decisions", json=_body(title, statement, rationale, domain, decided_by, review_by))
    if resp.status_code != 201:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("supersede")
def supersede(
    decision_id: str,
    title: str = typer.Option(..., "--title"),
    statement: str = typer.Option(..., "--statement"),
    domain: str = typer.Option(None, "--domain"),
    rationale: str = typer.Option(None, "--rationale"),
    decided_by: str = typer.Option(None, "--decided-by"),
    review_by: str = typer.Option(None, "--review-by"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Record a decision that replaces an existing one."""
    resp = api_post(
        f"/api/decisions/{encode_segment(decision_id)}/supersession",
        json=_body(title, statement, rationale, domain, decided_by, review_by),
    )
    if resp.status_code != 201:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("confirm")
def confirm(decision_id: str, as_json: bool = typer.Option(False, "--json", help="Print JSON")):
    """Confirm a decision recorded in your name."""
    resp = api_post(f"/api/decisions/{encode_segment(decision_id)}/confirmation")
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("reject")
def reject(decision_id: str, note: str = typer.Option(..., "--note"), as_json: bool = typer.Option(False, "--json")):
    """Reject a pending decision recorded in your name, or withdraw one you recorded."""
    resp = api_post(f"/api/decisions/{encode_segment(decision_id)}/rejection", json={"note": note})
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("retire")
def retire(
    decision_id: str, reason: str = typer.Option(..., "--reason"), as_json: bool = typer.Option(False, "--json")
):
    """End a decision without a replacement."""
    resp = api_post(f"/api/decisions/{encode_segment(decision_id)}/retirement", json={"reason": reason})
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("reaffirm")
def reaffirm(
    decision_id: str,
    review_by: str = typer.Option(None, "--review-by", help="Next review date, YYYY-MM-DD"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Confirm a decision still holds."""
    resp = api_post(f"/api/decisions/{encode_segment(decision_id)}/reaffirmation", json={"review_by": review_by})
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("edit")
def edit(
    decision_id: str,
    title: str = typer.Option(None, "--title"),
    rationale: str = typer.Option(None, "--rationale"),
    review_by: str = typer.Option(None, "--review-by"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Edit an active decision's title, rationale or review date."""
    body = {k: v for k, v in {"title": title, "rationale": rationale, "review_by": review_by}.items() if v is not None}
    resp = api_patch(f"/api/decisions/{encode_segment(decision_id)}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)
