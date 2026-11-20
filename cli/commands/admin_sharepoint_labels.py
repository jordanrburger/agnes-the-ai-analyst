from __future__ import annotations

import json
from typing import Any

import typer

from cli.client import api_get, api_post

labels_app = typer.Typer(help="Inspect what the SharePoint sensitivity-label filter has read.")

OUTCOMES = (
    "labelled",
    "no_label",
    "unreadable_encrypted",
    "unsupported_type",
    "forbidden",
    "not_found",
    "throttled",
    "error",
)


def _path(connection_id: str, suffix: str) -> str:
    return f"/api/admin/sharepoint/connections/{connection_id}/labels{suffix}"


def _body_or_exit(resp: Any) -> dict[str, Any]:
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        typer.echo(f"Error {resp.status_code}: {detail}", err=True)
        raise typer.Exit(1)
    body: dict[str, Any] = resp.json()
    return body


def _counts_line(title: str, counts: dict[str, int]) -> str:
    return f"{title}: " + (", ".join(f"{key} {value}" for key, value in counts.items()) or "none")


@labels_app.command("summary")
def labels_summary(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show what the sensitivity-label reads of one SharePoint connection found.

    Counts by outcome, label, library and extension, plus files whose label changed and whether their cTag moved."""
    body = _body_or_exit(api_get(_path(connection_id, "/summary")))
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    settings = body["settings"]
    totals = body["totals"]
    typer.echo(
        f"filter: mode {settings['mode']}, {len(settings['excluded_label_ids'])} excluded label(s), "
        f"on_unreadable {settings['on_unreadable']}, max_reads_per_run {settings['max_reads_per_run']}, "
        f"applies to this connection: {'yes' if settings['applies_to_connection'] else 'no'}"
    )
    typer.echo(
        f"files read: {totals['items']} ({totals['reads']} reads) · skipped {totals['skipped']} · "
        f"would skip (audit) {totals['would_skip']} · stored copies removed {totals['purged']} · "
        f"last read {totals['last_seen_at'] or 'never'}"
    )
    typer.echo(_counts_line("outcomes", body["by_outcome"]))
    typer.echo(_counts_line("decisions", body["by_decision"]))
    typer.echo(_counts_line("labels", body["by_label"]))
    for scope in body["by_scope"]:
        typer.echo(
            f"library {scope['scope_id']}: {scope['items']} read, {scope['labelled']} labelled, "
            f"{scope['skipped']} skipped, {scope['would_skip']} would skip"
        )
    for row in body["by_extension"]:
        kind = "not labelable" if row["outcome"] == "unsupported_type" else "label unreadable (encrypted)"
        typer.echo(f"{kind}: .{row['ext'] or '?'} {row['count']}")
    changes = body["label_changes"]
    typer.echo(
        f"label changed on {changes['total']} file(s): cTag moved on {changes['ctag_moved']}, "
        f"unchanged on {changes['ctag_unchanged']}"
    )


@labels_app.command("items")
def labels_items(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    outcome: str = typer.Option(None, "--outcome", help=f"One of {', '.join(OUTCOMES)}"),
    decision: str = typer.Option(None, "--decision", help="keep, skip_label, skip_unreadable or audit_only"),
    label_id: str = typer.Option(None, "--label-id", help="Only files carrying this label id"),
    scope_id: str = typer.Option(None, "--scope-id", help="Only this library (drive id)"),
    ext: str = typer.Option(None, "--ext", help="Only this extension, without the dot"),
    changed: bool = typer.Option(None, "--changed/--unchanged", help="Only files whose label changed (or did not)"),
    limit: int = typer.Option(100, "--limit", min=1, max=500),
    offset: int = typer.Option(0, "--offset", min=0),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the files behind the label summary.

    Item id, library, extension, outcome, label ids and decision, newest first."""
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    for key, value in (
        ("outcome", outcome),
        ("decision", decision),
        ("label_id", label_id),
        ("scope_id", scope_id),
        ("ext", ext),
        ("changed", changed),
    ):
        if value is not None:
            params[key] = str(value).lower() if isinstance(value, bool) else value
    body = _body_or_exit(api_get(_path(connection_id, "/items"), params=params))
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"{body['total']} file(s), showing {len(body['items'])} from {body['offset']}")
    for item in body["items"]:
        typer.echo(
            f"{item['item_id']}\t{item['ext'] or '-'}\t{item['outcome']}\t{item['decision']}\t"
            f"{','.join(item['label_ids']) or '-'}\t{'purged' if item['purged_at'] else ''}"
        )


@labels_app.command("probe")
def labels_probe(
    connection_id: str = typer.Argument(..., help="SharePoint source_connections id"),
    drive_id: str = typer.Argument(..., help="Graph drive id of the file"),
    item_id: str = typer.Argument(..., help="Graph item id of the file"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Read one file's sensitivity labels now.

    Nothing is stored, skipped or removed."""
    body = _body_or_exit(api_post(_path(connection_id, "/probe"), json={"drive_id": drive_id, "item_id": item_id}))
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(
        f"{body['outcome']} (HTTP {body['http_status']}{', ' + body['error_code'] if body['error_code'] else ''}) in "
        f"{body['latency_ms']} ms · labels: {', '.join(body['label_ids']) or 'none'} · "
        f"matches the excluded list: {'yes' if body['excluded_label_match'] else 'no'} · "
        f"if enforced: {body['decision_if_enforced']}"
    )
