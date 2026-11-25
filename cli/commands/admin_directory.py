from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import typer
import yaml

from cli.client import api_delete, api_get, api_patch, api_post
from cli.commands.admin_directory_absences import absences_app
from cli.commands.admin_directory_main import _listed, _people, main_source_app
from cli.commands.admin_directory_source import admin_directory_source_app
from cli.commands.admin_directory_sync import admin_directory_sync_app, needed_permissions
from cli.lib.user_input import read_user_text

BASE = "/api/admin/directory"

admin_directory_app = typer.Typer(help="Admin: import where people sit in the company and who they report to.")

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


def _read_columns(path: Path) -> dict:
    try:
        data = yaml.safe_load(read_user_text(path))
    except yaml.YAMLError as exc:
        typer.echo(f"Error: {path} is not valid YAML or JSON: {exc}", err=True)
        raise typer.Exit(1) from None
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in data.items()
    ):
        typer.echo(
            "Error: the columns file must map a file header to a field, e.g. `Work Email: email`, "
            "or to `null` to leave the column out.",
            err=True,
        )
        raise typer.Exit(1)
    return data


def read_import_file(path: Path) -> tuple[dict, dict]:
    text = read_user_text(path)
    if path.suffix.lower() == ".csv":
        return {"csv": text}, {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        typer.echo(f"Error: {path} is not valid JSON: {exc}", err=True)
        raise typer.Exit(1) from None
    if isinstance(data, list):
        return {"rows": data}, {}
    if isinstance(data, dict) and isinstance(data.get("rows"), list):
        return {"rows": data["rows"]}, data
    typer.echo("Error: the JSON file must be a list of rows or an object with a `rows` list.", err=True)
    raise typer.Exit(1)


def _fields_text(fields: dict | None) -> str:
    parts = []
    for name, change in (fields or {}).items():
        before = " / ".join(change["before"]) if isinstance(change["before"], list) else change["before"]
        after = " / ".join(change["after"]) if isinstance(change["after"], list) else change["after"]
        parts.append(f"{name}: {before or '-'} -> {after or '-'}")
    return "; ".join(parts)


def _print_plan(body: dict, *, cap: int = 10, kind: str | None = None) -> None:
    summary = body["summary"]
    typer.echo(
        f"{body['source']} (plan {body['plan_id']}, {body['mode']}, {body['status']}): "
        f"{_people(summary['added'])} added, {_people(summary['changed'])} changed, "
        f"{_people(summary['removed'])} removed, {_people(summary['unchanged'])} unchanged; "
        f"{_people(summary['without_account'])} without an account yet"
    )
    if body["no_change"]:
        typer.echo("  Nothing changes: the source already holds exactly this.")
    for group in ("removed", "added", "changed"):
        items = [c for c in body["changes"] if c["kind"] == group]
        for item in items[:cap]:
            detail = f" ({_fields_text(item.get('fields'))})" if group == "changed" else ""
            typer.echo(f"  {group}: {item['email']}{detail}")
        if kind is None and summary[group] > min(len(items), cap):
            typer.echo(f"  … and {summary[group] - min(len(items), cap)} more {group} (use --json for the page)")
        elif kind is not None and len(items) > cap:
            typer.echo(f"  … and {len(items) - cap} more {group} (use --json for the page)")
    for notice in body["notices"]:
        typer.echo(f"  notice {notice['code']}: {notice['message']}")
    for guard in body["guards"]:
        typer.echo(f"  GUARD {guard['code']}: {guard['message']} Accept with --accept {guard['accept']}.")


def _plan_import(source: str, payload: dict) -> dict:
    resp = api_post(f"{BASE}/sources/{quote(source, safe='')}/imports", json=payload, timeout=300.0)
    if resp.status_code != 201:
        _fail(resp)
    return resp.json()


def _apply_plan(source: str, plan: dict, accept: list[str], *, as_json: bool) -> dict | None:
    pending = [g for g in plan["guards"] if g["accept"] not in accept]
    if pending:
        if as_json:
            typer.echo(json.dumps({**plan, "applied": False}, indent=2))
        else:
            _print_plan(plan)
            typer.echo("Nothing was changed. Review the guards above; the plan is kept for 24 hours.")
            codes = " ".join(f"--accept {g['accept']}" for g in pending)
            typer.echo(f"Apply it with: agnes admin directory plan apply {plan['plan_id']} --source {source} {codes}")
        raise typer.Exit(1)
    resp = api_post(
        f"{BASE}/sources/{quote(source, safe='')}/imports/{plan['plan_id']}/apply",
        json={"accept": accept},
        headers={"Idempotency-Key": f"cli-{plan['plan_id']}"},
        timeout=300.0,
    )
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _print_applied(body: dict) -> None:
    result = body["summary"].get("result") or {}
    version = f", version {result['version']}" if result.get("version") else ""
    typer.echo(f"Applied plan {body['plan_id']} to {body['source']}{version}.")
    if body["status"] == "applied" and not body["no_change"]:
        typer.echo(f"Undo it with: agnes admin directory plan revert {body['plan_id']} --source {body['source']}")


def _accept_list(accept: list[str] | None, force: bool, plan: dict) -> list[str]:
    chosen = list(accept or [])
    if force:
        chosen += [g["accept"] for g in plan["guards"]]
    return chosen


@admin_directory_app.command("import", rich_help_panel="Import")
def import_rows(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="A .json or .csv file"),
    source: str | None = typer.Option(None, "--source", help="Name of the directory the file came from, e.g. hr"),
    generated_at: str | None = typer.Option(
        None,
        "--generated-at",
        help="When the directory produced the file (ISO 8601). Default: the file's own value, else now",
    ),
    mode: str = typer.Option("replace", "--mode", help="replace, upsert or delete"),
    columns: Path | None = typer.Option(
        None, "--columns", exists=True, dir_okay=False, readable=True, help="YAML map from a file header to a field"
    ),
    unit_path_separator: str | None = typer.Option(
        None, "--unit-path-separator", help="Splits a unit_path cell into levels (default /)"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Plan the import and show it; nothing is written"),
    accept: list[str] | None = typer.Option(None, "--accept", help="Accept a guard by code, repeatable"),
    force: bool = typer.Option(False, "--force", help="Accept every guard the plan lists"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Plan an import of FILE for one source, then apply it.

    FILE is JSON (a list of rows, or an object with `source`, `generated_at` and `rows`) or CSV with a header,
    uploaded as it is and read on the server. Each row needs an `email`; `name`, `unit`, `unit_path`,
    `manager_email` and `title` are optional, and --columns maps other header names onto them. The file speaks
    only for the columns it has; an empty cell means unknown, so the next source in the source order fills it,
    unless the source holds that field even when empty (`source update --held-empty`).
    --mode replace (default) makes the file everyone the source holds; upsert adds or updates only the people
    named; delete removes the people named from this source. The plan is printed first. Guards refuse an empty
    file, one that removes many people, an older snapshot and rows with a bad email; accept one with --accept CODE
    or all with --force. --dry-run stops after the plan. Revert an applied import with `plan revert`.
    """
    payload_part, meta = read_import_file(file)
    resolved_source = source or _text(meta.get("source"))
    if not resolved_source:
        typer.echo("Error: name the source with --source (for example --source hr).", err=True)
        raise typer.Exit(1)
    if mode not in ("replace", "upsert", "delete"):
        typer.echo("Error: --mode must be replace, upsert or delete.", err=True)
        raise typer.Exit(1)
    payload: dict = {**payload_part, "mode": mode}
    stamp = generated_at or _text(meta.get("generated_at"))
    payload["generated_at"] = stamp or datetime.now(UTC).isoformat()
    if columns is not None:
        payload["columns"] = _read_columns(columns)
    if unit_path_separator:
        payload["unit_path_separator"] = unit_path_separator
    plan = _plan_import(resolved_source, payload)
    if dry_run:
        if as_json:
            typer.echo(json.dumps(plan, indent=2))
        else:
            _print_plan(plan)
            typer.echo(f"Import for real with: agnes admin directory import {file} --source {resolved_source}")
        return
    applied = _apply_plan(resolved_source, plan, _accept_list(accept, force, plan), as_json=as_json)
    if as_json:
        typer.echo(json.dumps(applied, indent=2))
        return
    _print_plan(plan)
    _print_applied(applied)


def _print_held(row: dict) -> None:
    if row.get("held_empty"):
        typer.echo(f"   holds when empty: {', '.join(row['held_empty'])}")


def _sync_providers() -> list[dict]:
    resp = api_get(f"{BASE}/sync")
    if resp.status_code != 200:
        return []
    return resp.json().get("providers", [])


@admin_directory_app.command("sources", rich_help_panel="Import")
def sources(
    order: str | None = typer.Option(
        None, "--order", help="Set the source order: imported source names, comma-separated, first wins a field first"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show every directory source in source order, or set that order.

    Per field, an admin edit wins, then the first source with a value for the field (the main source first, then
    imports and SCIM sources, then the identity providers in their own order), unless a source holds the field even
    when empty. Each provider shows its rank among the providers; move it with `source update sync:okta --rank N`.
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
    imports = sorted(
        (r for r in rows if r.get("kind", "import") not in ("admin", "sync")),
        key=lambda r: (not r.get("main"), r.get("rank") is None, r.get("rank") or 0),
    )
    ranked = {
        r["source"]: r
        for r in sorted(
            (r for r in rows if r.get("kind") == "sync"),
            key=lambda r: (r.get("rank") is None, r.get("rank") or 0, r["source"]),
        )
    }
    by_source = {p["source"]: p for p in providers}
    connected = [by_source[s] for s in ranked if by_source.get(s, {}).get("configured")]
    connected += [p for p in providers if p["configured"] and p["source"] not in ranked]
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
        stale = " STALE" if row.get("stale") else ""
        main = " MAIN SOURCE" if row.get("main") else ""
        typer.echo(
            f"{position}. {row['source']}{main}{stale}: generated {row['generated_at']}, imported {row['imported_at']}, "
            f"{_people(row['row_count'])}, {row['matched_count']} with an account, {row['unmatched_count']} without"
        )
        _print_held(row)
    for provider in connected:
        position += 1
        held = ranked.get(provider["source"], {})
        rank = f", rank {held['rank']} among the providers" if held.get("rank") is not None else ""
        line = (
            f"{position}. {provider['label']} sync ({provider['source']}{rank}): "
            f"{_people(provider['counts']['people'])}"
        )
        typer.echo(f"{line}, last read {provider['last_run_at'] or 'never'}")
        _print_held(held)
        needed = needed_permissions(provider)
        if needed:
            typer.echo(f"   Missing permission: {' and '.join(needed)}")
    for provider in offered:
        typer.echo(f"-. {provider['label']} sync ({provider['source']}): Not connected")


_CLEARABLE = ("columns", "stale-after-hours", "mass-removal-threshold")


@admin_directory_app.command("set-source", rich_help_panel="Import")
def set_source(
    source: str = typer.Argument(..., help="Name of the imported source to change"),
    columns: Path | None = typer.Option(
        None,
        "--columns",
        exists=True,
        dir_okay=False,
        readable=True,
        help="YAML or JSON file mapping file headers to fields; a header mapped to null is left out of every import",
    ),
    stale_after_hours: int | None = typer.Option(
        None,
        "--stale-after-hours",
        min=1,
        max=2160,
        help="Mark the source STALE after this many hours without an import",
    ),
    mass_removal_threshold: int | None = typer.Option(
        None,
        "--mass-removal-threshold",
        min=1,
        max=100,
        help="Percent of the source's people an import may remove before it is refused",
    ),
    clear: list[str] = typer.Option(
        [], "--clear", help="Clear a saved setting: columns, stale-after-hours or mass-removal-threshold (repeatable)"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Change an imported source's column map, stale limit or mass-removal limit.

    The settings apply to every later import of the source. --clear drops a saved setting, so the default applies again.
    Move a source in the source order with `sources --order`.
    """
    body: dict = {}
    if columns is not None:
        body["columns"] = _read_columns(columns)
    if stale_after_hours is not None:
        body["stale_after_hours"] = stale_after_hours
    if mass_removal_threshold is not None:
        body["mass_removal_threshold"] = mass_removal_threshold
    for name in clear:
        if name not in _CLEARABLE:
            typer.echo(f"Error: --clear takes one of {', '.join(_CLEARABLE)}.", err=True)
            raise typer.Exit(1)
        key = name.replace("-", "_")
        if key in body:
            typer.echo(f"Error: {name} is both set and cleared.", err=True)
            raise typer.Exit(1)
        body[key] = None
    if not body:
        typer.echo(
            "Error: nothing to change; give --columns, --stale-after-hours, --mass-removal-threshold or --clear.",
            err=True,
        )
        raise typer.Exit(1)
    resp = api_patch(f"{BASE}/sources/{quote(source, safe='')}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    if as_json:
        typer.echo(json.dumps(resp.json(), indent=2))
        return
    typer.echo(f"{source}: updated {', '.join(sorted(k.replace('_', '-') for k in body))}")


@admin_directory_app.command("remove-source", rich_help_panel="Import")
def remove_source(
    source: str = typer.Argument(..., help="Name of the imported source to remove"),
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Remove an imported source and the people it holds.

    The source disappears at once and its people depart the way a person an import stops listing does: a person
    no other source, directory sync or admin edit holds departs with the grace period and shows in the Departed
    list. Admin edits stay. It is recorded as an import, so `plan revert` brings the source back.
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
    typer.echo(f"Undo it with: agnes admin directory plan revert {body['plan_id']} --source {body['source']}")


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


@admin_directory_app.command("corrections", rich_help_panel="Reports")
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


@admin_directory_app.command("decide", rich_help_panel="Reports")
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


@admin_directory_app.command("orphans", rich_help_panel="Reports")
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
    "included": "included",
    "ignored": "ignored",
}


@person_app.command("show")
def person_show(
    email: str = typer.Argument(..., help="The person's email (or directory person id)"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show one person's directory record, admin edits, aliases and linked records."""
    resp = api_get(f"{BASE}/people/{quote(email, safe='')}")
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(result["email"])
    _print_person(result)
    _print_aliases(result)


@person_app.command("release")
def person_release(
    email: str = typer.Argument(..., help="The person's email (or directory person id)"),
    field: str = typer.Argument(..., help="unit, manager, title, name, hidden, included or ignored"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Release one admin edit so the field follows the sources again."""
    wanted = _RELEASE_FIELDS.get(field.strip().lower())
    if wanted is None:
        typer.echo("Error: FIELD must be one of unit, manager, title, name, hidden, included, ignored.", err=True)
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


@person_app.command("remove")
def person_remove(
    email: str = typer.Argument(..., help="The person's email"),
    source: str = typer.Option(..., "--source", help="The source to remove the person from"),
    accept: list[str] | None = typer.Option(None, "--accept", help="Accept a guard by code, repeatable"),
    force: bool = typer.Option(False, "--force", help="Accept every guard the plan lists"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Remove one person from one source, as a delete-mode import of one row.

    Only this source forgets the person; other sources and admin edits keep theirs. Revert it with `plan revert`.
    """
    plan = _plan_import(source, {"mode": "delete", "rows": [{"email": email}]})
    applied = _apply_plan(source, plan, _accept_list(accept, force, plan), as_json=as_json)
    if as_json:
        typer.echo(json.dumps(applied, indent=2))
        return
    _print_plan(plan)
    _print_applied(applied)


def _review_person(email: str, body: dict) -> None:
    resp = api_patch(f"{BASE}/people/{quote(email, safe='')}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    _print_person(resp.json())


@person_app.command("include")
def person_include(email: str = typer.Argument(..., help="The person's email (or directory person id)")) -> None:
    """Add a person only an identity provider lists to the directory."""
    _review_person(email, {"included": True})


@person_app.command("ignore")
def person_ignore(email: str = typer.Argument(..., help="The person's email (or directory person id)")) -> None:
    """Hide a person only an identity provider lists.

    They stay hidden until the provider says something different.
    """
    _review_person(email, {"ignored": True})


@person_app.command("left")
def person_left(
    email: str = typer.Argument(..., help="The person's email (or directory person id)"),
    undo: bool = typer.Option(False, "--undo", help="Take the mark back"),
) -> None:
    """Mark a person an admin keeps in the directory as having left."""
    _review_person(email, {"left": not undo})


admin_directory_app.add_typer(person_app, name="person", rich_help_panel="People")


@admin_directory_app.command("differences", rich_help_panel="People")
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


def _print_aliases(result: dict) -> None:
    if result.get("aliases"):
        typer.echo(f"  Aliases: {', '.join(result['aliases'])}")
    for record in result.get("linked") or []:
        typer.echo(f"  Linked record: {record['source']} {record['external_id']} ({record['email']})")


@admin_directory_app.command("unmatched", rich_help_panel="People")
def unmatched(
    limit: int = typer.Option(100, "--limit", min=1, max=200, help="How many to show, at most 200"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List provider records that could not be paired with one person."""
    params: dict = {"limit": limit}
    if cursor:
        params["cursor"] = cursor
    resp = api_get(f"{BASE}/unmatched", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["data"]:
        typer.echo("No provider record is waiting for a decision.")
        return
    for item in body["data"]:
        kind = f" [{item['kind']}]" if item.get("kind") else ""
        typer.echo(f"{item['id']}  {item['provider']}{kind}  {item['email']}  ({item['reason']})")
        for candidate in item["candidates"]:
            typer.echo(f"    could be {candidate['email']} ({candidate['person_id']})")
    if body["has_more"]:
        typer.echo(f"More: add --cursor {body['next_cursor']}")
    typer.echo("Decide with: agnes admin directory link EMAIL --unmatched ID")


@admin_directory_app.command("link", rich_help_panel="People")
def link(
    email: str = typer.Argument(..., help="The person's email (or directory person id)"),
    account: str | None = typer.Option(None, "--account", help="The Agnes account that is this person (id or email)"),
    unmatched_id: str | None = typer.Option(None, "--unmatched", help="An unmatched provider record's id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Link an account or an unmatched provider record to a person."""
    body = {"user_id": account, "unmatched_id": unmatched_id}
    resp = api_post(f"{BASE}/people/{quote(email, safe='')}/link", json=body)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"Linked to {result['email']}.")
    _print_aliases(result)


@admin_directory_app.command("unlink", rich_help_panel="People")
def unlink(
    email: str = typer.Argument(..., help="The person's email (or directory person id)"),
    unmatched_id: str | None = typer.Option(None, "--unmatched", help="Unlink this provider record instead"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Undo a link: the account, or with --unmatched a provider record."""
    params = {"unmatched_id": unmatched_id} if unmatched_id else None
    resp = api_delete(f"{BASE}/people/{quote(email, safe='')}/link", params=params)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"Unlinked from {result['email']}.")
    _print_aliases(result)


alias_app = typer.Typer(help="Add or remove an address that reaches one person.")


@alias_app.command("add")
def alias_add(
    email: str = typer.Argument(..., help="The person's email (or directory person id)"),
    alias: str = typer.Argument(..., help="The address to add"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Add an alias address to a person."""
    resp = api_post(f"{BASE}/people/{quote(email, safe='')}/aliases", json={"email": alias})
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"{alias} now reaches {result['email']}.")
    _print_aliases(result)


@alias_app.command("remove")
def alias_remove(
    email: str = typer.Argument(..., help="The person's email (or directory person id)"),
    alias: str = typer.Argument(..., help="The alias to remove"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Remove an alias address from a person."""
    resp = api_delete(f"{BASE}/people/{quote(email, safe='')}/aliases/{quote(alias, safe='')}")
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    typer.echo(f"{alias} no longer reaches {result['email']}.")
    _print_aliases(result)


admin_directory_app.add_typer(alias_app, name="alias", rich_help_panel="People")


@admin_directory_app.command("departed", rich_help_panel="People")
def departed(
    limit: int = typer.Option(100, "--limit", min=1, max=200, help="How many to show, at most 200"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List people the identity providers report as having left."""
    params: dict = {"limit": limit}
    if cursor:
        params["cursor"] = cursor
    resp = api_get(f"{BASE}/departed", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["data"]:
        typer.echo("Nobody is reported as having left.")
        return
    for item in body["data"]:
        state = "out of the chart" if item["past_grace"] else f"in the chart until {item['grace_ends_at']}"
        typer.echo(f"{item['email']}: left {item['departed_at']}, {state}")
    if body["has_more"]:
        typer.echo(f"More: add --cursor {body['next_cursor']}")


def _providers_text(providers: list[dict]) -> str:
    return ", ".join(f"{p['source']} {p['account_status']}" for p in providers)


def _review_page(path: str, limit: int, cursor: str | None, as_json: bool, empty: str, line) -> None:
    params: dict = {"limit": limit}
    if cursor:
        params["cursor"] = cursor
    resp = api_get(f"{BASE}/{path}", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["data"]:
        typer.echo(empty)
    for item in body["data"]:
        typer.echo(line(item))
    if body["has_more"]:
        typer.echo(f"More: add --cursor {body['next_cursor']}")
    typer.echo("source: server")


@admin_directory_app.command("only-in-provider", rich_help_panel="People")
def only_in_provider(
    limit: int = typer.Option(100, "--limit", min=1, max=200, help="How many to show, at most 200"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List people an identity provider lists whom the main source does not.

    Decide with `person include` or `person ignore`. The list lives only on the server, so there is no
    local copy to choose; the output ends with `source: server`.
    """
    _review_page(
        "only-in-provider",
        limit,
        cursor,
        as_json,
        "Nobody is listed only by an identity provider.",
        lambda item: (
            f"{item['email']}: {_providers_text(item['providers'])}" + (", admin edit" if item["edited"] else "")
        ),
    )


@admin_directory_app.command("provider-notices", rich_help_panel="People")
def provider_notices(
    limit: int = typer.Option(100, "--limit", min=1, max=200, help="How many to show, at most 200"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List people a provider reports as left whom a source still keeps.

    Where an admin keeps the person, mark them with `person left`. The list lives only on the server, so
    there is no local copy to choose; the output ends with `source: server`.
    """
    _review_page(
        "provider-notices",
        limit,
        cursor,
        as_json,
        "No identity provider reports someone the directory still keeps.",
        lambda item: (
            f"{item['email']}: kept by {item['held_by']}"
            + (" (admin)" if item["admin_held"] else "")
            + f", {_providers_text(item['providers'])}"
        ),
    )


plan_app = typer.Typer(help="Show, apply or revert an import plan.")

_PLAN_KINDS = ("added", "changed", "removed", "without_account")


def _kind_rejected(resp) -> bool:
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        return False
    return isinstance(detail, list) and any(
        "kind" in (item.get("loc") or []) for item in detail if isinstance(item, dict)
    )


def _plan_path(source: str, plan_id: str, suffix: str = "") -> str:
    return f"{BASE}/sources/{quote(source, safe='')}/imports/{quote(plan_id, safe='')}{suffix}"


@plan_app.command("show")
def plan_show(
    plan_id: str = typer.Argument(..., help="The plan's id"),
    source: str = typer.Option(..., "--source", help="The source the plan belongs to"),
    kind: str | None = typer.Option(
        None, "--kind", help="Only added, changed, removed or without_account (added or changed, no account) people"
    ),
    limit: int = typer.Option(100, "--limit", min=1, max=500, help="How many changes to fetch"),
    cursor: str | None = typer.Option(None, "--cursor", help="changes_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show one import plan or applied import with its changes."""
    params: dict = {"limit": limit}
    if kind:
        if kind not in _PLAN_KINDS:
            typer.echo(f"Error: --kind must be one of {', '.join(_PLAN_KINDS)}; got {kind!r}.", err=True)
            raise typer.Exit(1)
        params["kind"] = kind
    if cursor:
        params["cursor"] = cursor
    resp = api_get(_plan_path(source, plan_id), params=params)
    if resp.status_code == 422 and kind and _kind_rejected(resp):
        typer.echo(f"Error: --kind must be one of {', '.join(_PLAN_KINDS)}; got {kind!r}.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_plan(body, cap=limit, kind=kind)
    if body["has_more_changes"]:
        typer.echo(f"More changes: add --cursor {body['changes_cursor']}")


@plan_app.command("apply")
def plan_apply(
    plan_id: str = typer.Argument(..., help="The plan's id"),
    source: str = typer.Option(..., "--source", help="The source the plan belongs to"),
    accept: list[str] | None = typer.Option(None, "--accept", help="Accept a guard by code, repeatable"),
    force: bool = typer.Option(False, "--force", help="Accept every guard the plan lists"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Apply an import plan that is waiting.

    A plan comes from `import --dry-run`, from an import a guard refused, or from `plan revert`.
    """
    resp = api_get(_plan_path(source, plan_id), params={"limit": 1})
    if resp.status_code != 200:
        _fail(resp)
    plan = resp.json()
    applied = _apply_plan(source, plan, _accept_list(accept, force, plan), as_json=as_json)
    if as_json:
        typer.echo(json.dumps(applied, indent=2))
        return
    _print_applied(applied)


@plan_app.command("revert")
def plan_revert(
    plan_id: str = typer.Argument(..., help="The applied import to undo"),
    source: str = typer.Option(..., "--source", help="The source the import belongs to"),
    apply_now: bool = typer.Option(False, "--apply", help="Apply the revert plan at once"),
    accept: list[str] | None = typer.Option(None, "--accept", help="Accept a guard by code, repeatable"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Plan the undo of an applied import: the source goes back to what it held before."""
    resp = api_post(_plan_path(source, plan_id, "/revert"))
    if resp.status_code != 201:
        _fail(resp)
    plan = resp.json()
    if apply_now:
        applied = _apply_plan(source, plan, list(accept or []), as_json=as_json)
        if as_json:
            typer.echo(json.dumps(applied, indent=2))
            return
        _print_plan(plan)
        _print_applied(applied)
        return
    if as_json:
        typer.echo(json.dumps(plan, indent=2))
        return
    _print_plan(plan)
    typer.echo(f"Apply it with: agnes admin directory plan apply {plan['plan_id']} --source {source}")


admin_directory_app.add_typer(plan_app, name="plan", rich_help_panel="Import")


@admin_directory_app.command("history", rich_help_panel="Import")
def history(
    source: str = typer.Argument(..., help="The imported source"),
    limit: int = typer.Option(20, "--limit", min=1, max=50, help="How many imports to show"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List a source's imports, newest first, with their status and channel."""
    params: dict = {"limit": limit}
    if cursor:
        params["cursor"] = cursor
    resp = api_get(f"{BASE}/sources/{quote(source, safe='')}/imports", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["data"]:
        typer.echo(f"No imports of {source} yet.")
        return
    for item in body["data"]:
        s = item["summary"]
        undo = ", reverts another import" if item.get("reverts") else ""
        if item.get("superseded_by"):
            undo += f", discarded by the revert {item['superseded_by']}"
        typer.echo(
            f"{item['plan_id']} {item['created_at']} [{item['status']}] {item['mode']} via {item['channel']}{undo}: "
            f"+{s['added']} ~{s['changed']} -{s['removed']}"
        )
    if body["has_more"]:
        typer.echo(f"More: add --cursor {body['next_cursor']}")


admin_directory_app.add_typer(admin_directory_sync_app, name="sync", rich_help_panel="Sync")
admin_directory_app.add_typer(admin_directory_source_app, name="source", rich_help_panel="Sync")
admin_directory_app.add_typer(main_source_app, name="main-source", rich_help_panel="Import")
admin_directory_app.add_typer(absences_app, name="absences", rich_help_panel="Import")
