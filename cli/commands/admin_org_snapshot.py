from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path

import typer

from cli.client import api_get, api_post

BASE = "/api/admin/org-snapshot"

admin_org_snapshot_app = typer.Typer(help="Admin: the org snapshot that groups people by team on the Activity center")

_ROW_FIELDS = ("email", "manager_email", "manager_name", "tribe", "team", "leader", "title")

_ALIASES = {
    "email": ("email", "emailWork", "workEmail"),
    "manager_email": ("manager_email", "managerEmail"),
    "manager_name": ("manager_name", "managerName"),
    "tribe": ("tribe",),
    "team": ("team",),
    "leader": ("leader", "steamLeader"),
    "title": ("title", "jobTitle"),
}


def _fail(resp) -> None:
    try:
        body = resp.json()
        msg = body.get("detail") or body.get("error") or resp.text
    except (ValueError, AttributeError):
        msg = resp.text
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


def _text(value) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _pick(record: dict, field: str) -> str | None:
    for key in _ALIASES[field]:
        value = _text(record.get(key))
        if value:
            return value
    return None


def _normalize_rows(records: list[dict]) -> tuple[list[dict], int]:
    by_worker = {_text(r.get("workerId")): r for r in records if _text(r.get("workerId"))}
    rows: list[dict] = []
    skipped = 0
    for record in records:
        row = {field: _pick(record, field) for field in _ROW_FIELDS}
        manager = by_worker.get(_text(record.get("managerWorkerId")) or "")
        if manager is not None:
            row["manager_email"] = row["manager_email"] or _pick(manager, "email")
            row["manager_name"] = row["manager_name"] or _text(manager.get("fullName"))
        if not row["email"]:
            skipped += 1
            continue
        rows.append(row)
    return rows, skipped


def _read_file(path: Path) -> tuple[dict, list[dict]]:
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as handle:
            return {}, list(csv.DictReader(handle))
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {}, data
    if isinstance(data, dict) and isinstance(data.get("rows"), list):
        return data, data["rows"]
    typer.echo("Error: the JSON file must be a list of rows or an object with a `rows` list.", err=True)
    raise typer.Exit(1)


@admin_org_snapshot_app.command("push")
def push(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="A .json or .csv file"),
    source: str | None = typer.Option(None, "--source", help="Name of the directory the file came from, e.g. brain"),
    generated_at: str | None = typer.Option(
        None,
        "--generated-at",
        help="When the directory produced the file (ISO 8601). Default: the file's own value, else now",
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Replace the org snapshot of one source with the people in FILE.

    FILE is JSON (a list of rows, or an object with `source`, `generated_at` and `rows`) or CSV with a header.
    Each row needs an email (`email` or `emailWork`); `manager_email`, `manager_name`, `tribe`, `team`,
    `leader` (or `steamLeader`) and `title` (or `jobTitle`) are optional. When rows carry `workerId` and
    `managerWorkerId`, as `brain org export --format csv` does, the manager's name and email are filled in
    from the manager's own row. Rows without an email are skipped. Rows whose email matches no Agnes user
    are reported and not stored.
    """
    meta, records = _read_file(file)
    rows, skipped = _normalize_rows(records)
    resolved_source = source or _text(meta.get("source"))
    if not resolved_source:
        typer.echo("Error: name the source with --source (for example --source brain).", err=True)
        raise typer.Exit(1)
    resolved_generated_at = generated_at or _text(meta.get("generated_at")) or datetime.now(UTC).isoformat()
    resp = api_post(
        BASE,
        json={"source": resolved_source, "generated_at": resolved_generated_at, "rows": rows},
        timeout=120.0,
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "skipped_without_email": skipped}, indent=2))
        return
    typer.echo(
        f"{body['source']}: {body['matched_count']} of {body['row_count']} rows matched an Agnes user, "
        f"{body['unmatched_count']} did not"
    )
    if skipped:
        typer.echo(f"  {skipped} rows had no email and were not sent")
    for email in body["unmatched_emails"][:20]:
        typer.echo(f"  unmatched: {email}")
    if len(body["unmatched_emails"]) > 20:
        typer.echo(f"  … and {len(body['unmatched_emails']) - 20} more (use --json for the full list)")


@admin_org_snapshot_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Show the stored org snapshots: source, when generated and imported, and how many rows matched."""
    resp = api_get(BASE)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["snapshots"]:
        typer.echo("No org snapshot stored. The leaderboard groups people by group until one is pushed.")
        typer.echo("Push one with: agnes admin org-snapshot push <file.json|file.csv> --source <name>")
        return
    for snap in body["snapshots"]:
        typer.echo(
            f"{snap['source']}: generated {snap['generated_at']}, imported {snap['imported_at']}, "
            f"{snap['matched_count']} of {snap['row_count']} rows matched, {snap['unmatched_count']} unmatched"
        )
