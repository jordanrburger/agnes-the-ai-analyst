from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put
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
        email = _text(record.get("email"))
        if not email:
            skipped += 1
            continue
        row: dict = {"email": email}
        for field in _ROW_FIELDS:
            if field == "email" or field not in record:
                continue
            row[field] = _path(record[field]) if field == "unit_path" else _text(record[field])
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
    The file speaks only for the columns it has: a column in the header (or a key on a row) decides that
    field for these people even when a cell is empty, and a column left out changes nothing.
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
def sources(
    order: str | None = typer.Option(
        None, "--order", help="Set the source order: imported source names, comma-separated, first wins a field first"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show every directory source in source order, or set that order.

    Per field, an admin edit wins, then the first imported source that speaks for the field, then directory sync.
    --order hr,lms puts hr first and lms second; imported sources you leave out follow in their old order.
    """
    if order is not None:
        names = [n.strip() for n in order.split(",") if n.strip()]
        if not names or len(set(names)) != len(names):
            typer.echo("Error: --order needs distinct source names, e.g. --order hr,lms.", err=True)
            raise typer.Exit(1)
        for position, name in enumerate(names, 1):
            resp = api_patch(f"{BASE}/sources/{quote(name, safe='')}", json={"rank": position})
            if resp.status_code != 200:
                _fail(resp)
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
    imports = [r for r in rows if r.get("kind", "import") not in ("admin", "sync")]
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
    unless another source, directory sync or an admin edit still holds them. Admin edits stay. It cannot be undone.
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


def _edit_text(edit: dict) -> str:
    value = edit["value"]
    if edit["field"] == "unit" and isinstance(value, dict):
        value = " / ".join(
            value.get("unit_path") or [value.get("unit")] if (value.get("unit_path") or value.get("unit")) else []
        )
    shown = "empty" if value in (None, "", []) else value
    reason = f" ({edit['reason']})" if edit.get("reason") else ""
    return f"{edit['field']} = {shown}{reason}"


def _print_person(body: dict) -> None:
    record = body.get("record")
    state = "hidden" if body["hidden"] else "visible"
    typer.echo(f"{body['email']} ({state}, person {body['person_id']})")
    if record:
        path = " / ".join(
            record.get("unit_path") or [record["unit"]] if (record.get("unit_path") or record.get("unit")) else []
        )
        filled = record.get("filled_from") or {}

        def shown(field: str, value: str) -> str:
            return f"{value} ({filled.get(field) or record['source']})" if value != "-" else value

        typer.echo(
            f"  unit {shown('unit', path or '-')}, manager {shown('manager_email', record.get('manager_email') or '-')}, "
            f"title {shown('title', record.get('title') or '-')}, name {shown('name', record.get('name') or '-')}"
        )
    for edit in body["edits"]:
        typer.echo(f"  admin edit: {_edit_text(edit)}")


person_app = typer.Typer(help="Set or release admin edits of one person.")


@person_app.command("set")
def person_set(
    email: str = typer.Argument(..., help="The person's email (or directory person id)"),
    title: str | None = typer.Option(None, "--title", help="Job title; an empty value says there is none"),
    unit: str | None = typer.Option(None, "--unit", help="The person's unit; an empty value says there is none"),
    unit_path: str | None = typer.Option(
        None, "--unit-path", help="Units from the top down, /-separated, e.g. Sales/EMEA/Retail"
    ),
    manager: str | None = typer.Option(None, "--manager", help="Manager's email; an empty value says there is none"),
    name: str | None = typer.Option(None, "--name", help="The person's name"),
    hidden: bool | None = typer.Option(
        None, "--hidden/--visible", help="Remove the person from the directory, or show them again"
    ),
    reason: str | None = typer.Option(None, "--reason", help="Why, up to 500 characters; stored with each edit"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Set fields of one person as admin edits.

    An admin edit wins over every source and every sync, and survives each import until it is released with
    `agnes admin directory person release`. Only the options you pass are set; an empty value such as
    `--title ""` is an edit that says the field is empty.
    """
    body: dict = {}
    if title is not None:
        body["title"] = _text(title)
    if name is not None:
        body["name"] = _text(name)
    if manager is not None:
        body["manager_email"] = _text(manager)
    if unit is not None:
        body["unit"] = _text(unit)
    if unit_path is not None:
        body["unit_path"] = _path(unit_path)
    if hidden is not None:
        body["hidden"] = hidden
    if reason is not None:
        body["reason"] = _text(reason)
    if not {k for k in body if k != "reason"}:
        typer.echo(
            "Error: nothing to set; pass at least one of --title, --unit, --unit-path, --manager, --name, --hidden.",
            err=True,
        )
        raise typer.Exit(1)
    resp = api_patch(f"{BASE}/people/{quote(email, safe='')}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    _print_person(result)


_RELEASE_FIELDS = {
    "unit": "unit",
    "manager": "manager_email",
    "manager_email": "manager_email",
    "title": "title",
    "name": "name",
    "hidden": "hidden",
}


@person_app.command("release")
def person_release(
    email: str = typer.Argument(..., help="The person's email (or directory person id)"),
    field: str = typer.Argument(..., help="unit, manager, title, name or hidden"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Release one admin edit so the field follows the sources again."""
    wanted = _RELEASE_FIELDS.get(field.strip().lower())
    if wanted is None:
        typer.echo("Error: FIELD must be one of unit, manager, title, name, hidden.", err=True)
        raise typer.Exit(1)
    resp = api_delete(f"{BASE}/people/{quote(email, safe='')}/edits/{wanted}")
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"Released the {field} edit of {result['email']}.")
    _print_person(result)


admin_directory_app.add_typer(person_app, name="person")


@admin_directory_app.command("differences")
def differences(
    limit: int = typer.Option(100, "--limit", min=1, max=200, help="How many to show, at most 200"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List admin edits whose value differs from what the sources give.

    Admin edits and the imported sources live only on the server, so there is no local copy to choose;
    the output ends with `source: server`.
    """
    params: dict = {"limit": limit}
    if cursor:
        params["cursor"] = cursor
    resp = api_get(f"{BASE}/differences", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["data"]:
        typer.echo("No admin edit differs from the sources.")
        typer.echo("source: server")
        return
    for item in body["data"]:
        admin_value = " / ".join(item["admin_value"]) if isinstance(item["admin_value"], list) else item["admin_value"]
        source_value = item["source_value"]
        if isinstance(source_value, list):
            source_value = " / ".join(source_value)
        source = f" ({item['source']})" if item.get("source") else ""
        typer.echo(
            f"{item['email']}: {item['field']} is {admin_value or 'empty'} by admin edit, "
            f"the sources give {source_value or 'nothing'}{source}"
        )
    if body["has_more"]:
        typer.echo(f"More: add --cursor {body['next_cursor']}")
    typer.echo("Release one with: agnes admin directory person release EMAIL FIELD")
    typer.echo("source: server")


admin_directory_app.add_typer(admin_directory_sync_app, name="sync")
