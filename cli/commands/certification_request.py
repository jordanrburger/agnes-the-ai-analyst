import json as json_lib
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.client import api_get, api_post, error_detail, error_detail_object

certification_request_app = typer.Typer(help="Ask for a metric or certified query to be certified")


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    if resp.status_code == 404 and isinstance(detail, dict) and detail.get("code") == "feature_disabled":
        typer.echo("Error: metric governance is turned off on this instance.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _print(data: Any) -> None:
    typer.echo(json_lib.dumps(data, indent=2, default=str))


@certification_request_app.command("suggest")
def suggest(
    query: str = typer.Argument(..., help="Words from the metric or question"),
    as_json: bool = typer.Option(False, "--json", help="Print the matches as JSON"),
):
    """Find metrics, certified queries and open requests that already match, before filing."""
    resp = api_get("/api/certification-requests/suggestions", params={"q": query})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        _print(data)
        return
    for metric in data["metrics"]:
        typer.echo(f"metric           {metric['id']:40s} {metric.get('approval_state') or '-'}")
    for item in data["certified_queries"]:
        typer.echo(f"certified-query  {item['slug']:40s} {item['state']}")
    for item in data["requests"]:
        typer.echo(f"request          {item['id']:40s} {item['votes']} vote(s)  {item['question']}")
    if not (data["metrics"] or data["certified_queries"] or data["requests"]):
        typer.echo("Nothing matches. File a request with `agnes certification-request file`.")


@certification_request_app.command("file")
def file_request(
    question: str = typer.Argument(..., help="The business question that needs a certified answer"),
    metric: str | None = typer.Option(None, "--metric", help="Metric id the answer should rely on"),
    certified_query: str | None = typer.Option(None, "--certified-query", help="Certified query id or slug"),
    description: str | None = typer.Option(None, "--description", help="What a not-yet-existing metric should mean"),
    expected: str | None = typer.Option(None, "--expected", help="The value you expect (at most 500 characters)"),
    artifact: str | None = typer.Option(None, "--artifact", help="Artifact id whose number prompted the request"),
    query_name: str | None = typer.Option(None, "--query-name", help="That artifact's query name"),
    result_id: str | None = typer.Option(None, "--result-id", help="That artifact's result id"),
    as_json: bool = typer.Option(False, "--json", help="Print the outcome as JSON"),
):
    """File a certification request, or add your vote when an open one already covers it."""
    body: dict[str, Any] = {
        "question": question,
        "metric_id": metric,
        "certified_query_id": certified_query,
        "proposed_metric_description": description,
        "example_expected_value": expected,
    }
    if artifact:
        body["occurrence"] = {"artifact_id": artifact, "query_name": query_name, "result_id": result_id}
    resp = api_post("/api/certification-requests", json={k: v for k, v in body.items() if v is not None})
    if resp.status_code not in (200, 201):
        _fail(resp)
    data = resp.json()
    if as_json:
        _print(data)
        return
    request = data["request"]
    verb = "Filed" if data["outcome"] == "created" else "Added your vote to"
    typer.echo(f"{verb} {request['id']} ({request['votes']} vote(s)).")


@certification_request_app.command("vote")
def vote(request_id: str = typer.Argument(..., help="Certification request id")):
    """Add your vote to an open certification request."""
    resp = api_post(f"/api/certification-requests/{encode_segment(request_id)}/vote")
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Voted for {request_id} ({resp.json()['votes']} vote(s)).")


@certification_request_app.command("list")
def list_requests(
    status: str = typer.Option("open", "--status", help="open (default), resolved or all"),
    as_json: bool = typer.Option(False, "--json", help="Print the queue as JSON"),
):
    """List certification requests, open first, by votes then age (admin)."""
    resp = api_get("/api/admin/certification-requests", params={"status": status})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        _print(data)
        return
    for item in data["items"]:
        target = item.get("metric_id") or item.get("certified_query_id") or "new metric"
        typer.echo(f"{item['id']}  {item['status']:9s} {item['votes']:3d} vote(s)  {target}  {item['question']}")
    typer.echo(f"\n{data['count']} request(s)")


@certification_request_app.command("resolve")
def resolve(
    request_id: str = typer.Argument(..., help="Certification request id"),
    kind: str = typer.Option(
        ..., "--kind", help="approved_metric, certified_query, duplicate (of another request) or declined"
    ),
    ref: str | None = typer.Option(None, "--ref", help="Metric id, certified query id or slug, or request id"),
    note: str | None = typer.Option(None, "--note", help="What was done about it"),
):
    """Resolve a certification request (admin); requester and voters are notified."""
    resp = api_post(
        f"/api/admin/certification-requests/{encode_segment(request_id)}/resolve",
        json={k: v for k, v in {"resolution_kind": kind, "resolution_ref": ref, "resolution_note": note}.items() if v},
    )
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Resolved {request_id} as {kind}.")
