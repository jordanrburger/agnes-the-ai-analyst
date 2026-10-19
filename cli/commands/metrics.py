import json
from urllib.parse import quote

import typer

from cli.api_paths import encode_segment
from cli.client import api_get, api_post, error_detail

metrics_app = typer.Typer(help="Work on the metrics you own: what waits on you, and reports of a wrong answer")
reports_app = typer.Typer(help="Reports of a wrong answer about a metric you own")
metrics_app.add_typer(reports_app, name="reports")


def _fail(resp) -> None:
    if resp.status_code == 501:
        typer.echo("Error: metric owners need a Postgres-backed instance.", err=True)
    else:
        typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@metrics_app.command("waiting")
def waiting(
    metric_id: str = typer.Argument(..., help="Metric id, e.g. revenue/mrr"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """What waits on a metric you own: proposed changes and reports of a wrong answer.

    The metric's owner or an admin. Mirrors `GET /api/metric-catalog/{metric_id}/waiting`.
    """
    resp = api_get(f"/api/metric-catalog/{quote(metric_id, safe='/')}/waiting")
    if resp.status_code == 404:
        typer.echo(f"Nothing to show for {metric_id!r}: you do not own it, or metric governance is off.", err=True)
        typer.echo("  Find your metrics: agnes catalog --metrics", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    findings = body.get("findings") or []
    reports = body.get("reports") or []
    if not findings and not reports:
        typer.echo(f"Nothing waits on {metric_id}.")
        return
    for finding in findings:
        label = "fix" if finding.get("target_kind") == "source_gap" else "change"
        typer.echo(f"{label:<7} {finding['id']}  {finding['title']}")
    for report in reports:
        typer.echo(f"report  {report['id']}  {report['question']}")
    if reports:
        typer.echo("  Resolve a report: agnes metrics reports resolve <id> --note '<what you did>'")


@reports_app.command("resolve")
def resolve(
    feedback_id: str = typer.Argument(..., help="Report id from `agnes metrics waiting <metric_id>`"),
    note: str | None = typer.Option(None, "--note", help="What was done about it, recorded on the report"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Close a report of a wrong answer about a metric you own, on the record.

    The metric's owner or an admin. Mirrors `POST /api/semantic-feedback/{feedback_id}/resolution`.
    """
    resp = api_post(f"/api/semantic-feedback/{encode_segment(feedback_id)}/resolution", json={"resolution_note": note})
    if resp.status_code == 404:
        typer.echo(f"No report {feedback_id!r} on a metric you own.", err=True)
        typer.echo("  Find the id: agnes metrics waiting <metric_id>", err=True)
        raise typer.Exit(1)
    if resp.status_code == 409:
        typer.echo(f"Already resolved: {feedback_id}", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Resolved: {feedback_id} by {body.get('resolved_by')}")
