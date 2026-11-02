from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import typer

from cli.client import api_get, api_put
from cli.lib.user_input import read_user_text

BASE = "/api/admin/directory"

admin_directory_app = typer.Typer(help="Admin: import where people sit in the company and who they report to.")

_ROW_FIELDS = ("email", "unit", "unit_path", "manager_email", "title")
_PATH_SEPARATOR = "/"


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


def _path(value) -> list[str] | None:
    if isinstance(value, list):
        parts = [_text(v) for v in value]
    else:
        parts = [_text(v) for v in str(value or "").split(_PATH_SEPARATOR)]
    cleaned = [p for p in parts if p]
    return cleaned or None


def _normalize_rows(records: list[dict]) -> tuple[list[dict], int]:
    rows: list[dict] = []
    skipped = 0
    for record in records:
        row = {field: _text(record.get(field)) for field in _ROW_FIELDS if field != "unit_path"}
        row["unit_path"] = _path(record.get("unit_path"))
        if not row["email"]:
            skipped += 1
            continue
        rows.append(row)
    return rows, skipped


def _read_file(path: Path) -> tuple[dict, list[dict]]:
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as handle:
            return {}, list(csv.DictReader(handle))
    try:
        data = json.loads(read_user_text(path))
    except json.JSONDecodeError as exc:
        typer.echo(f"Error: {path} is not valid JSON: {exc}", err=True)
        raise typer.Exit(1) from None
    if isinstance(data, list):
        return {}, data
    if isinstance(data, dict) and isinstance(data.get("rows"), list):
        return data, data["rows"]
    typer.echo("Error: the JSON file must be a list of rows or an object with a `rows` list.", err=True)
    raise typer.Exit(1)


@admin_directory_app.command("import")
def import_rows(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="A .json or .csv file"),
    source: str | None = typer.Option(None, "--source", help="Name of the directory the file came from, e.g. hr"),
    generated_at: str | None = typer.Option(
        None,
        "--generated-at",
        help="When the directory produced the file (ISO 8601). Default: the file's own value, else now",
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Replace what one source knows about people with the rows in FILE.

    FILE is JSON (a list of rows, or an object with `source`, `generated_at` and `rows`) or CSV with a header.
    Each row needs an `email`; `unit`, `unit_path` (units from the top down, `/`-separated in CSV),
    `manager_email` and `title` are optional. Rows without an email are skipped. Every other row is stored,
    and the ones whose person has no account yet are listed so you know what is visible today.
    """
    meta, records = _read_file(file)
    rows, skipped = _normalize_rows(records)
    resolved_source = source or _text(meta.get("source"))
    if not resolved_source:
        typer.echo("Error: name the source with --source (for example --source hr).", err=True)
        raise typer.Exit(1)
    resolved_generated_at = generated_at or _text(meta.get("generated_at")) or datetime.now(UTC).isoformat()
    resp = api_put(
        f"{BASE}/sources/{quote(resolved_source, safe='')}",
        json={"generated_at": resolved_generated_at, "rows": rows},
        timeout=120.0,
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "skipped_without_email": skipped}, indent=2))
        return
    typer.echo(
        f"{body['source']}: {body['row_count']} people stored, {body['matched_count']} with an account, "
        f"{body['unmatched_count']} without one yet"
    )
    if skipped:
        typer.echo(f"  {skipped} rows had no email and were not sent")
    for email in body["unmatched_emails"][:20]:
        typer.echo(f"  no account yet: {email}")
    if len(body["unmatched_emails"]) > 20:
        typer.echo(f"  … and {len(body['unmatched_emails']) - 20} more (use --json for the full list)")
    typer.echo(
        "The Activity center groups people by unit once instance.activity_leaderboard_teams is set to "
        "`directory` in Instance settings."
    )


@admin_directory_app.command("sources")
def sources(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Show the directory's sources and how much of each is visible today."""
    resp = api_get(f"{BASE}/sources")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["sources"]:
        typer.echo("No directory imported yet.")
        typer.echo("Import one with: agnes admin directory import <file.json|file.csv> --source <name>")
        return
    for row in body["sources"]:
        typer.echo(
            f"{row['source']}: generated {row['generated_at']}, imported {row['imported_at']}, "
            f"{row['row_count']} people, {row['matched_count']} with an account, {row['unmatched_count']} without"
        )
