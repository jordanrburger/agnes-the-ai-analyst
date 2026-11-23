import json as json_lib
from pathlib import Path
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.client import (
    QUERY_TIMEOUT_S,
    api_delete,
    api_get,
    api_patch,
    api_post,
    api_put,
    error_detail,
    error_detail_object,
)
from cli.lib.user_input import decode_user_text, read_user_text
from cli.query_hints import row_scope_note

CERTIFY_TIMEOUT_S = 90.0

certified_query_app = typer.Typer(help="Certified queries: parameterised SELECTs checked against a reference result")


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    if resp.status_code == 404 and isinstance(detail, dict) and detail.get("code") == "feature_disabled":
        if detail.get("switch") == "certified_query_mcp_inputs":
            typer.echo("Error: MCP inputs of certified queries are turned off on this instance.", err=True)
        else:
            typer.echo("Error: metric governance is turned off on this instance.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    if isinstance(detail, dict) and detail.get("connect_url"):
        typer.echo(f"Connect your account: {detail['connect_url']}", err=True)
    raise typer.Exit(1)


def _read_json(path: Path, what: str) -> Any:
    try:
        return json_lib.loads(decode_user_text(path))
    except (OSError, ValueError) as e:
        typer.echo(f"Error: cannot read {what}: {e}", err=True)
        raise typer.Exit(2)


def _read_text(path: Path, what: str) -> str:
    try:
        return read_user_text(path)
    except OSError as e:
        typer.echo(f"Error: cannot read {what}: {e}", err=True)
        raise typer.Exit(2)


def _ref(query_id: str) -> str:
    return encode_segment(query_id)


@certified_query_app.command("list")
def list_queries(
    owner: str = typer.Option("all", "--owner", help="all (default) or mine"),
    state: str = typer.Option("all", "--state", help="all, certified, stale or uncertified"),
    query: str | None = typer.Option(None, "--query", help="Match title, slug, question or metric id"),
    metric: str | None = typer.Option(None, "--metric", help="Only queries linked to this metric id"),
    limit: int = typer.Option(100, "--limit", help="Page size (1-500)"),
    cursor: str | None = typer.Option(None, "--cursor", help="Fetch one page from a previous next_cursor"),
    as_json: bool = typer.Option(False, "--json", help="Print the rows as JSON"),
):
    """List certified queries you can read, with their certification state.

    Without --cursor every page is fetched; with it, one page.
    """
    rows: list[dict[str, Any]] = []
    page_cursor = cursor
    while True:
        params: dict[str, Any] = {"owner": owner, "state": state, "limit": limit}
        if query:
            params["q"] = query
        if metric:
            params["metric_id"] = metric
        if page_cursor:
            params["cursor"] = page_cursor
        resp = api_get("/api/certified-queries", params=params)
        if resp.status_code != 200:
            _fail(resp)
        page = resp.json()
        rows.extend(page["data"])
        page_cursor = page.get("next_cursor")
        if cursor is not None or not page["has_more"] or not page_cursor:
            break
    data = {"data": rows, "has_more": bool(page_cursor), "next_cursor": page_cursor}
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2, default=str))
        return
    for row in rows:
        owner_ref = row.get("owner") or {}
        typer.echo(
            f"{row['slug']:32s} {row['certification']['state']:12s} "
            f"{owner_ref.get('email') or 'no owner':30s} {row['title']}"
        )
    typer.echo(f"\n{len(rows)} certified query(ies)")
    if page_cursor:
        typer.echo(f"More available: --cursor {page_cursor}")


@certified_query_app.command("show")
def show_query(
    query_id: str = typer.Argument(..., help="Query id or slug"),
    as_json: bool = typer.Option(False, "--json", help="Print the full query as JSON"),
):
    """Show a certified query: SQL, parameters, inputs, hash and certification."""
    resp = api_get(f"/api/certified-queries/{_ref(query_id)}")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2, default=str))
        return
    owner_ref = data.get("owner") or {}
    cert = data["certification"]
    typer.echo(f"{data['slug']}: {data['title']}")
    typer.echo(f"Question:        {data['question']}")
    typer.echo(f"Owner:           {owner_ref.get('email') or 'none (an admin assigns one)'}")
    typer.echo(f"Definition hash: {data['definition_hash']}")
    typer.echo(f"Refresh on open: {'on' if data.get('refresh_on_open') else 'off'}")
    typer.echo(f"Certification:   {cert['state']}" + (f" ({cert['reason']})" if cert.get("reason") else ""))
    check = data.get("check")
    if check:
        reason = f" ({check['reason']})" if check.get("reason") else ""
        typer.echo(f"Daily check:     {check['health']}{reason}, last run {check.get('last_check_at') or 'never'}")
        if check.get("inputs_changed"):
            typer.echo(f"Inputs changed since certification: {', '.join(check['inputs_changed'])}")
        for name, columns in (check.get("inputs_missing_columns") or {}).items():
            typer.echo(f"Input {name}: no row had {', '.join(columns)} in the last check")
    typer.echo("Parameters:")
    typer.echo(json_lib.dumps(data["parameters"], indent=2))
    if data.get("inputs"):
        typer.echo("Inputs:")
        typer.echo(json_lib.dumps(data["inputs"], indent=2))
    typer.echo("SQL:")
    typer.echo(data["sql"])


@certified_query_app.command("create")
def create_query(
    slug: str = typer.Option(..., "--slug", help="Short unique name"),
    title: str = typer.Option(..., "--title", help="Title"),
    question: str = typer.Option(..., "--question", help="The business question the query answers"),
    sql_file: Path = typer.Option(..., "--sql-file", help="File holding the SELECT with $name placeholders"),
    params_file: Path | None = typer.Option(None, "--params-file", help="JSON file holding the parameter list"),
    inputs_file: Path | None = typer.Option(
        None, "--inputs-file", help="JSON file holding the list of MCP inputs the SQL reads by name"
    ),
    metric_id: str | None = typer.Option(None, "--metric-id", help="Metric this query belongs to"),
):
    """Create a certified query. It starts uncertified and without an owner."""
    body: dict[str, Any] = {
        "slug": slug,
        "title": title,
        "question": question,
        "sql": _read_text(sql_file, "the SQL file"),
        "parameters": _read_json(params_file, "the parameters file") if params_file else [],
        "inputs": _read_json(inputs_file, "the inputs file") if inputs_file else [],
    }
    if metric_id:
        body["metric_id"] = metric_id
    resp = api_post("/api/certified-queries", json=body)
    if resp.status_code != 201:
        _fail(resp)
    data = resp.json()
    typer.echo(f"Created {data['slug']} (hash {data['definition_hash']}).")


@certified_query_app.command("update")
def update_query(
    query_id: str = typer.Argument(..., help="Query id or slug"),
    title: str | None = typer.Option(None, "--title"),
    question: str | None = typer.Option(None, "--question"),
    sql_file: Path | None = typer.Option(None, "--sql-file"),
    params_file: Path | None = typer.Option(None, "--params-file"),
    inputs_file: Path | None = typer.Option(
        None, "--inputs-file", help="JSON file holding the list of MCP inputs; [] removes them"
    ),
    metric_id: str | None = typer.Option(None, "--metric-id"),
    clear_metric_id: bool = typer.Option(False, "--clear-metric-id", help="Detach the query from its metric"),
):
    """Edit a certified query (owner or admin). A changed definition needs certifying again."""
    if clear_metric_id and metric_id is not None:
        typer.echo("Error: --metric-id and --clear-metric-id cannot be combined.", err=True)
        raise typer.Exit(2)
    body: dict[str, Any] = {}
    if title is not None:
        body["title"] = title
    if question is not None:
        body["question"] = question
    if sql_file is not None:
        body["sql"] = _read_text(sql_file, "the SQL file")
    if params_file is not None:
        body["parameters"] = _read_json(params_file, "the parameters file")
    if inputs_file is not None:
        body["inputs"] = _read_json(inputs_file, "the inputs file")
    if metric_id is not None:
        body["metric_id"] = metric_id
    if clear_metric_id:
        body["metric_id"] = None
    if not body:
        typer.echo("Error: nothing to change.", err=True)
        raise typer.Exit(2)
    resp = api_patch(f"/api/certified-queries/{_ref(query_id)}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    typer.echo(f"Updated {data['slug']} (hash {data['definition_hash']}, {data['certification']['state']}).")


@certified_query_app.command("delete")
def delete_query(query_id: str = typer.Argument(..., help="Query id or slug")):
    """Delete a certified query (owner or admin). Its certifications are revoked."""
    resp = api_delete(f"/api/certified-queries/{_ref(query_id)}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Deleted {query_id}.")


@certified_query_app.command("certify")
def certify_query(
    query_id: str = typer.Argument(..., help="Query id or slug"),
    reference_file: Path = typer.Option(
        ..., "--reference-file", help="JSON file with reference_params, expected_result and optional tolerance"
    ),
    expected_hash: str = typer.Option(..., "--expected-hash", help="definition_hash from `certified-query show`"),
):
    """Run the query as its owner and certify it when the result matches the reference."""
    reference = _read_json(reference_file, "the reference file")
    if not isinstance(reference, dict):
        typer.echo("Error: the reference file must hold a JSON object.", err=True)
        raise typer.Exit(2)
    body = {
        "reference_params": reference.get("reference_params", {}),
        "expected_result": reference.get("expected_result"),
        "tolerance": reference.get("tolerance"),
        "expected_definition_hash": expected_hash,
    }
    resp = api_put(f"/api/certified-queries/{_ref(query_id)}/certification", json=body, timeout=CERTIFY_TIMEOUT_S)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    typer.echo(f"{data['slug']} is {data['certification']['state']}.")


@certified_query_app.command("revoke")
def revoke_query(
    query_id: str = typer.Argument(..., help="Query id or slug"),
    reason: str = typer.Option(..., "--reason", help="Why the certification is withdrawn"),
):
    """Revoke the certification of a query (owner or admin)."""
    resp = api_post(f"/api/certified-queries/{_ref(query_id)}/certification/revoke", json={"reason": reason})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Revoked the certification of {query_id}.")


@certified_query_app.command("refresh-policy")
def query_refresh_policy(
    query_id: str = typer.Argument(..., help="Query id or slug"),
    refresh_on_open: bool = typer.Option(
        ...,
        "--refresh-on-open/--no-refresh-on-open",
        help="Let reports refresh this query's numbers when a reader opens them",
    ),
):
    """Set whether reports refresh this query when a reader opens them.

    Only the query's owner or an admin can change it.
    """
    resp = api_put(f"/api/certified-queries/{_ref(query_id)}/refresh-policy", json={"refresh_on_open": refresh_on_open})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    state = "on" if data.get("refresh_on_open") else "off"
    typer.echo(f"{data['slug']}: refresh on open {state}.")


@certified_query_app.command("check")
def check_query(query_id: str = typer.Argument(..., help="Query id or slug")):
    """Queue an immediate check of the query's certification (admin)."""
    resp = api_post(f"/api/admin/certified-queries/{_ref(query_id)}/check")
    if resp.status_code != 202:
        _fail(resp)
    typer.echo(f"Queued a check of {query_id}. Read the result with `agnes certified-query show {query_id}`.")


def _typed_value(param_type: str | None, raw: str) -> Any:
    try:
        if param_type == "int":
            return int(raw)
        if param_type == "float":
            return float(raw)
    except ValueError:
        return raw
    if param_type == "bool" and raw.lower() in ("true", "false"):
        return raw.lower() == "true"
    return raw


def _run_params(query_id: str, pairs: list[str]) -> dict[str, Any]:
    raw: dict[str, str] = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not sep or not name.strip():
            typer.echo(f"Error: --param takes NAME=VALUE, got {pair!r}.", err=True)
            raise typer.Exit(2)
        raw[name.strip()] = value
    if not raw:
        return {}
    resp = api_get(f"/api/certified-queries/{_ref(query_id)}")
    if resp.status_code != 200:
        _fail(resp)
    types = {spec.get("name"): spec.get("type") for spec in resp.json().get("parameters") or []}
    return {name: _typed_value(types.get(name), value) for name, value in raw.items()}


@certified_query_app.command("run")
def run_query(
    query_id: str = typer.Argument(..., help="Query id or slug"),
    params: list[str] | None = typer.Option(
        None, "--param", help="NAME=VALUE for a declared parameter; repeat for each. Typed as the query declares"
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the whole answer as JSON"),
):
    """Run a certified query as yourself and print its rows.

    The query runs on the server with your own access: your tables, your tool
    grants and your own sign-in to each source its inputs read. Nothing runs
    locally, because only the server holds your sign-ins to MCP sources. The
    rows go to stdout as tab-separated text; the certification state, the
    daily check, the inputs that were fetched, a note when an access policy
    filtered the rows and a truncation warning go to stderr, ending with
    source: server. With --json the whole answer goes to stdout, including
    row_scope and "source": "server".
    """
    body = {"params": _run_params(query_id, params or [])}
    resp = api_post(f"/api/certified-queries/{_ref(query_id)}/run", json=body, timeout=QUERY_TIMEOUT_S)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2, default=str))
        return
    typer.echo("\t".join(str(c) for c in data["columns"]))
    for row in data["rows"]:
        typer.echo("\t".join("" if v is None else str(v) for v in row))
    cert = data["certification"]
    typer.echo(f"{data['slug']}: {cert['state']}" + (f" ({cert['reason']})" if cert.get("reason") else ""), err=True)
    check = data.get("check")
    if check:
        typer.echo(f"Daily check: {check['health']}, last run {check.get('last_check_at') or 'never'}", err=True)
    for meta in data.get("inputs_meta") or []:
        typer.echo(
            f"Input {meta['name']}: {meta['row_count']} rows in {meta['pages']} page(s), fetched {meta['fetched_at']}",
            err=True,
        )
        if meta.get("missing_columns"):
            typer.echo(f"Input {meta['name']}: no row had {', '.join(meta['missing_columns'])}", err=True)
    scope_note = row_scope_note(data.get("row_scope"))
    if scope_note:
        typer.echo(scope_note, err=True)
    if data.get("truncated"):
        typer.echo(f"Truncated: only the first {data['row_count']} rows are shown.", err=True)
    typer.echo("source: server", err=True)


@certified_query_app.command("owner")
def query_owner(
    query_id: str = typer.Argument(..., help="Query id or slug"),
    owner: str | None = typer.Argument(None, help="Owner email or user id"),
    remove: bool = typer.Option(False, "--remove", help="Remove the owner instead of assigning one"),
):
    """Assign (or with --remove, clear) the owner of a certified query (admin)."""
    if remove == (owner is not None):
        typer.echo("Error: give an owner email, or --remove without one.", err=True)
        raise typer.Exit(2)
    path = f"/api/admin/certified-query-owners/{_ref(query_id)}"
    if remove:
        resp = api_delete(path)
        if resp.status_code != 204:
            _fail(resp)
        typer.echo(f"Removed the owner of {query_id}.")
        return
    resp = api_put(path, json={"owner": owner})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    typer.echo(f"{data['slug']} is now owned by {(data['owner'] or {}).get('email') or owner}.")
