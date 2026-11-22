import json as json_lib
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.client import api_get, api_post, error_detail, error_detail_object

admin_data_request_app = typer.Typer(help="List and resolve Data Requests, the data agents reported missing.")


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    if resp.status_code == 404 and isinstance(detail, dict) and detail.get("code") == "cant_answer_reports_disabled":
        typer.echo("Error: Can't-Answer Reports are turned off on this instance.", err=True)
        raise typer.Exit(1)
    if isinstance(detail, dict) and detail.get("code") == "data_request_source_hints_disabled":
        typer.echo("Error: tracking data requests in progress is turned off on this instance.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _print(data: Any) -> None:
    typer.echo(json_lib.dumps(data, indent=2, default=str))


@admin_data_request_app.command("list")
def list_requests(
    query: str = typer.Argument("", help="Words that must all appear in what is missing"),
    state: str = typer.Option("open", "--state", help="open, closed or all"),
    limit: int = typer.Option(50, "--limit", help="Page size, 1-200"),
    offset: int = typer.Option(0, "--offset", help="Rows to skip"),
    as_json: bool = typer.Option(False, "--json", help="Print the page as JSON"),
):
    """List Data Requests, most-asked first."""
    params: dict[str, Any] = {"state": state, "limit": limit, "offset": offset}
    if query:
        params["q"] = query
    resp = api_get("/api/admin/data-requests", params=params)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        _print(data)
        return
    for item in data["items"]:
        typer.echo(f"{item['id']:24s} {item['state']:9s} {item['people']:3d} people  {item['what']}")
    if not data["items"]:
        typer.echo("No data requests.")
    elif data["has_more"]:
        typer.echo(f"More: --offset {offset + limit}")


@admin_data_request_app.command("show")
def show(
    request_id: str = typer.Argument(..., help="Data Request id"),
    as_json: bool = typer.Option(False, "--json", help="Print it as JSON"),
):
    """Show one Data Request with every report filed into it."""
    resp = api_get(f"/api/admin/data-requests/{encode_segment(request_id)}")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        _print(data)
        return
    typer.echo(f"{data['what']}  ({data['state']}, {data['people']} people, {data['reports']} reports)")
    for hint in data.get("source_hints") or []:
        place = " / ".join(part for part in (hint["system"], hint["location"]) if part)
        used_by = f"  used by {hint['report']}" if hint["report"] else ""
        typer.echo(f'Lives in: {place or "?"}{used_by}  "{hint["quote"]}"')
    for report in data["request_reports"]:
        tables = f"  tables: {', '.join(report['table_ids'])}" if report["table_ids"] else ""
        who = report.get("reporter") or report.get("user_id")
        if report.get("found_by_session_analysis"):
            typer.echo(f"- Found by session analysis{f' ({who})' if who else ''}: {report['question']}{tables}")
        else:
            typer.echo(f"- {who} via {report['surface']}: {report['question']}{tables}")
        if report.get("conversation_url"):
            typer.echo(f"  conversation: {report['conversation_url']}")
        if report["detail"]:
            typer.echo(f"  {report['detail']}")


@admin_data_request_app.command("resolve")
def resolve(
    request_id: str = typer.Argument(..., help="Data Request id"),
    resolution: str = typer.Option(..., "--as", help="added, duplicate or declined"),
    note: str = typer.Option("", "--note", help="Why; required for declined. Reporters may see it"),
    table: list[str] = typer.Option([], "--table", help="With added: a table that now holds the data (repeatable)"),
    duplicate_of: str = typer.Option("", "--duplicate-of", help="With duplicate: the other open Data Request id"),
    as_json: bool = typer.Option(False, "--json", help="Print the resolved request as JSON"),
):
    """Resolve a Data Request as added, a duplicate of another, or declined."""
    body: dict[str, Any] = {"resolution": resolution, "note": note, "table_ids": table}
    if duplicate_of:
        body["duplicate_of"] = duplicate_of
    resp = api_post(f"/api/admin/data-requests/{encode_segment(request_id)}/resolve", json=body)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        _print(data)
        return
    typer.echo(f"{request_id} is now {data['state']}.")


@admin_data_request_app.command("start")
def start(
    request_id: str = typer.Argument(..., help="Data Request id"),
    as_json: bool = typer.Option(False, "--json", help="Print the request as JSON"),
):
    """Mark a Data Request in progress; the people who asked see it."""
    resp = api_post(f"/api/admin/data-requests/{encode_segment(request_id)}/start")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        _print(data)
        return
    typer.echo(f"{request_id} is now {data['state']}.")
