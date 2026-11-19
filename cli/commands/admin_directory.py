from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_post, api_put
from cli.commands.admin_directory_sync import admin_directory_sync_app
from cli.lib.user_input import read_user_text

BASE = "/api/admin/directory"

admin_directory_app = typer.Typer(help="Admin: import where people sit in the company and who they report to.")

_ROW_FIELDS = ("email", "name", "unit", "unit_path", "manager_email", "title")
_PATH_SEPARATOR = "/"


def _fail(resp) -> None:
    try:
        body = resp.json()
        msg = body.get("detail") or body.get("error") or resp.text
    except (ValueError, AttributeError):
        msg = resp.text
    if isinstance(msg, dict):
        msg = msg.get("message") or msg.get("error") or resp.text
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


def _source() -> None:
    typer.echo("source: server")


def _people(count: int) -> str:
    return f"{count} person" if count == 1 else f"{count} people"


def _listed(label: str, emails: list[str], total: int, *, cap: int = 20) -> None:
    for email in emails[:cap]:
        typer.echo(f"  {label}: {email}")
    if total > min(len(emails), cap):
        typer.echo(f"  … and {total - min(len(emails), cap)} more (use --json for the list)")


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
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Check the file and show who would be added and removed; nothing is written"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Replace what one source knows about people with the rows in FILE.

    FILE is JSON (a list of rows, or an object with `source`, `generated_at` and `rows`) or CSV with a header.
    Each row needs an `email`; `name`, `unit`, `unit_path` (units from the top down, `/`-separated in CSV),
    `manager_email` and `title` are optional. Rows without an email are skipped. Every other row is stored,
    and the ones whose person has no account yet are listed so you know what is visible today.
    A file with no row that has an email is refused. The answer says how many people were added, removed and
    kept; --dry-run shows the same without writing anything.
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
        json={"generated_at": resolved_generated_at, "rows": rows, "dry_run": dry_run},
        timeout=120.0,
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "skipped_without_email": skipped}, indent=2))
        return
    if dry_run:
        typer.echo(
            f"{body['source']} (dry run, nothing written): would add {_people(body['would_add'])}, "
            f"remove {_people(body['would_remove'])}, keep {_people(body['would_keep'])}; "
            f"{_people(body['unmatched_count'])} without an account yet"
        )
        if skipped:
            typer.echo(f"  {skipped} rows had no email and were not sent")
        _listed("would remove", body["would_remove_emails"], body["would_remove"])
        _listed("would add", body["would_add_emails"], body["would_add"])
        typer.echo(f"Import for real with: agnes admin directory import {file} --source {body['source']}")
        return
    typer.echo(
        f"{body['source']}: {body['row_count']} people stored, {body['matched_count']} with an account, "
        f"{body['unmatched_count']} without one yet"
    )
    typer.echo(
        f"  {_people(body['added_count'])} added, {_people(body['removed_count'])} removed, "
        f"{_people(body['kept_count'])} kept"
    )
    _listed("removed", body["removed_emails"], body["removed_count"])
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


def _sync_providers() -> list[dict]:
    resp = api_get(f"{BASE}/sync")
    if resp.status_code != 200:
        return []
    return resp.json().get("providers", [])


@admin_directory_app.command("sources")
def sources(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Show every directory source, in the order it wins, with its people today."""
    resp = api_get(f"{BASE}/sources")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    providers = _sync_providers()
    if as_json:
        typer.echo(json.dumps({**body, "sync": providers}, indent=2))
        return
    rows = body["sources"]
    admin = [r for r in rows if r.get("kind") == "admin"]
    imports = sorted(
        (r for r in rows if r.get("kind", "import") not in ("admin", "sync")),
        key=lambda r: r["imported_at"],
        reverse=True,
    )
    connected = [p for p in providers if p["configured"]]
    offered = [p for p in providers if not p["configured"]]
    if not (admin or imports or connected):
        typer.echo("No directory imported yet.")
        typer.echo("Import one with: agnes admin directory import <file.json|file.csv> --source <name>")
    position = 0
    for row in admin:
        position += 1
        typer.echo(
            f"{position}. Admin edits ({row['source']}): {_people(row['row_count'])}, updated {row['imported_at']}"
        )
    for row in imports:
        position += 1
        typer.echo(
            f"{position}. {row['source']}: generated {row['generated_at']}, imported {row['imported_at']}, "
            f"{_people(row['row_count'])}, {row['matched_count']} with an account, {row['unmatched_count']} without"
        )
    for provider in connected:
        position += 1
        line = f"{position}. {provider['label']} sync ({provider['source']}): {_people(provider['counts']['people'])}"
        typer.echo(f"{line}, last read {provider['last_run_at'] or 'never'}")
        if provider["missing_scope"]:
            typer.echo(f"   Missing permission: {provider['missing_scope']}")
    for provider in offered:
        typer.echo(f"-. {provider['label']} sync ({provider['source']}): Not connected")


@admin_directory_app.command("remove-source")
def remove_source(
    source: str = typer.Argument(..., help="Name of the imported source to remove"),
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Remove an imported source and the people it holds.

    It has the same effect as an import that no longer lists any of them: the people leave the directory
    unless directory sync still reports them, and fields an admin corrected leave with them. It cannot be undone.
    """
    if not yes and not typer.confirm(f"Remove the source {source!r} and every person it holds?"):
        typer.echo("Nothing removed.")
        raise typer.Exit(1)
    resp = api_delete(f"{BASE}/sources/{quote(source, safe='')}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"{body['source']}: removed, {_people(body['removed_count'])} left the directory")
    _listed("removed", body["removed_emails"], body["removed_count"])


def _who(ref: dict | None) -> str:
    if not ref:
        return "nobody"
    return ref.get("name") or ref.get("email") or ref.get("user_id") or "unknown"


def _named(ref: dict | None) -> str | None:
    if not ref:
        return None
    email = ref.get("email") or ""
    name = (ref.get("name") or "").strip()
    return f"{name} ({email})" if name and email and name != email else email or name or None


@admin_directory_app.command("corrections")
def corrections(
    show_all: bool = typer.Option(False, "--all", help="Also show applied and declined reports"),
    limit: int = typer.Option(100, "--limit", min=1, max=200, help="How many reports to show, at most 200"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List the reports people made about a wrong manager, unit, title or name.

    Reports live only on the server, so there is no local copy to choose; the output ends with
    `source: server`.
    """
    params: dict = {"state": "all" if show_all else "open", "limit": limit}
    if cursor:
        params["cursor"] = cursor
    resp = api_get(f"{BASE}/corrections", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["data"]:
        if body["total"] > 0:
            typer.echo("No reports on this page; run again without --cursor.")
            _source()
            return
        typer.echo("No correction reports yet." if show_all else "No correction reports wait for a decision.")
        _source()
        return
    shown = len(body["data"])
    typer.echo(f"{body['open_count']} open; {shown} of {body['total']} reports shown on this page")
    for item in body["data"]:
        current = _named(item.get("current_manager")) or item.get("current") or "nothing"
        proposed = _named(item.get("proposed_manager")) or item["proposed"]
        source = f" from {item['current_source']}" if item.get("current_source") else ""
        typer.echo(
            f"{item['id']} [{item['state']}] {_named(item['about'])}: {item['field']} is {current}{source}, "
            f"should be {proposed} (reported by {_who(item['reporter'])})"
        )
        if item.get("note"):
            typer.echo(f"  note: {item['note']}")
    if body["has_more"]:
        typer.echo(f"More reports: add --cursor {body['next_cursor']}")
    typer.echo("Decide with: agnes admin directory decide CORRECTION_ID apply|decline")
    _source()


@admin_directory_app.command("decide")
def decide(
    correction_id: str = typer.Argument(..., help="The report's id"),
    decision: str = typer.Argument(..., help="apply or decline"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Apply or decline a correction report."""
    resp = api_post(f"{BASE}/corrections/{quote(correction_id, safe='')}/decide", json={"decision": decision})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"{body['id']}: {body['state']} ({body['field']} of {body['about']['email']}: {body['proposed']})")


@admin_directory_app.command("orphans")
def orphans(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """List agents whose owner was deactivated, with who could take each over.

    Agents and their owners live only on the server, so there is no local copy to choose; the output ends
    with `source: server`.
    """
    resp = api_get(f"{BASE}/orphans")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["data"]:
        typer.echo("Every agent has an active owner.")
        _source()
        return
    for item in body["data"]:
        agent = item["agent"]
        typer.echo(
            f"{agent['name']} ({agent['id']}, {item['status']}): owner {_who(item['owner'])} "
            f"deactivated {item['owner_deactivated_at']}"
        )
        if not item["candidates"]:
            typer.echo(f"  no candidate; transfer with: agnes admin agents transfer {agent['id']} --to EMAIL")
        for candidate in item["candidates"]:
            person = candidate["person"]
            typer.echo(
                f"  {candidate['role']}: {_who(person)}; transfer with: "
                f"agnes admin agents transfer {agent['id']} --to {person['email']}"
            )
    _source()


admin_directory_app.add_typer(admin_directory_sync_app, name="sync")
