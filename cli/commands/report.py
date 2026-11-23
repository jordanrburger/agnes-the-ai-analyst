import json as json_lib
from typing import Any

import typer

from cli.client import api_get, api_post, error_detail, error_detail_object

report_app = typer.Typer(help="Report what an agent could not answer.")


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    code = detail.get("code") if isinstance(detail, dict) else None
    if resp.status_code == 404 and code == "cant_answer_reports_disabled":
        typer.echo("Error: Can't-Answer Reports are turned off on this instance.", err=True)
        raise typer.Exit(1)
    if resp.status_code == 429:
        typer.echo(f"Not logged: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@report_app.command("cant-answer")
def cant_answer(
    question: str = typer.Argument(..., help="The question, in the asker's own words (at most 500 characters)"),
    missing: str = typer.Option(..., "--missing", help="What is missing: data or definition"),
    what: str = typer.Option(..., "--what", help='A short name for the missing thing, e.g. "daily refunds by country"'),
    detail: str = typer.Option("", "--detail", help="Where you looked and why it did not do"),
    table: list[str] = typer.Option([], "--table", help="A table you looked at that lacks the data (repeatable)"),
    connector: str = typer.Option("", "--connector", help='The source system that has the data, e.g. "Stripe"'),
    source_system: str = typer.Option("", "--source-system", help="Where the person said the data lives: the system"),
    source_location: str = typer.Option("", "--source-location", help="The schema or table the person named"),
    source_report: str = typer.Option("", "--source-report", help="A report or dashboard the person said uses it"),
    source_quote: str = typer.Option("", "--source-quote", help="The person's own words saying where it lives"),
    session: str | None = typer.Option(None, "--session", help="The Claude Code or Codex session id (detected when omitted)"),
    client: str | None = typer.Option(None, "--client", help="claude-code or codex, with --session"),
    as_json: bool = typer.Option(False, "--json", help="Print the outcome as JSON"),
):
    """File a Can't-Answer Report: what data or definition is missing, never an answer."""
    from cli.commands.memory_user import _source

    if missing not in ("data", "definition"):
        typer.echo("Error: --missing must be data or definition.", err=True)
        raise typer.Exit(2)
    body: dict[str, Any] = {"question": question, "missing": missing, "what": what, "detail": detail}
    if table:
        body["table_ids"] = table
    if connector:
        body["connector"] = connector
    hint = {"system": source_system, "location": source_location, "report": source_report, "quote": source_quote}
    if any(hint.values()):
        body["source_hint"] = hint
    body.update(_source(session, client))
    resp = api_post("/api/cant-answer-reports", json=body, headers={"X-Agnes-Client": "cli"})
    if resp.status_code not in (200, 201):
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    typer.echo(f"Recorded {data['report_id']}. The admins will see what is missing.")


@report_app.command("cant-answer-list")
def cant_answer_list(
    limit: int = typer.Option(50, "--limit", help="Page size, 1-200"),
    offset: int = typer.Option(0, "--offset", help="Rows to skip"),
    as_json: bool = typer.Option(False, "--json", help="Print the page as JSON"),
):
    """List your own Can't-Answer Reports, newest first, with what became of each."""
    resp = api_get("/api/cant-answer-reports", params={"limit": limit, "offset": offset})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    for item in data["items"]:
        typer.echo(f"{item['state']:9s} {item['created_at'][:10]}  {item['question']}")
        if item.get("closing_note"):
            typer.echo(f"          {item['closing_note']}")
    if not data["items"]:
        typer.echo("No Can't-Answer Reports.")
    elif data["has_more"]:
        typer.echo(f"More: --offset {offset + limit}")
