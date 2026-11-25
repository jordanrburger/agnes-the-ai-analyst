from __future__ import annotations

import csv
import io
import json
import shlex
from pathlib import Path
from urllib.parse import quote

import typer

from cli.client import api_put
from cli.lib.user_input import read_user_text

FIELDS = ("email", "start_date", "end_date", "start_half_day", "end_half_day", "status")
ABSENCES_RANGE_CAPABILITY = "absences-range"

absences_app = typer.Typer(help="Import who is away, so People shows it.")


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


def _keep(row: dict) -> dict:
    kept = {}
    for key, value in row.items():
        name = str(key or "").strip().lower()
        if name not in FIELDS or value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value and name != "status":
                continue
        kept[name] = value
    return kept


def read_absences_file(path: Path) -> tuple[list[dict], str | None, str | None]:
    text = read_user_text(path)
    if path.suffix.lower() == ".csv":
        return [_keep(row) for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff")))], None, None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        typer.echo(f"Error: {path} is not valid JSON: {exc}", err=True)
        raise typer.Exit(1) from None
    rows = data.get("rows") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        typer.echo("Error: the JSON file must be a list of rows or an object with a `rows` list.", err=True)
        raise typer.Exit(1)
    bounds = data if isinstance(data, dict) else {}
    return [_keep(row) for row in rows], bounds.get("from_date"), bounds.get("to_date")


def resolve_range(
    flag_from: str | None, flag_to: str | None, file_from: str | None, file_to: str | None
) -> tuple[str | None, str | None]:
    for name, value in (("--from", flag_from), ("--to", flag_to)):
        if value is not None and not value.strip():
            typer.echo(f"Error: {name} is empty. Give a date, or leave the option out.", err=True)
            raise typer.Exit(1)
    return flag_from or file_from, flag_to or file_to


def require_range_support(from_date: str | None, to_date: str | None) -> None:
    if not (from_date or to_date):
        return
    from cli.lib.server_features import fetch_server_features

    live = fetch_server_features()
    if live is None or ABSENCES_RANGE_CAPABILITY not in live:
        typer.echo(
            "Error: this server did not confirm that it imports absences for a range (an older release, or it "
            "could not be reached). Nothing was sent, because an older server would ignore the range and replace "
            "more of the source.",
            err=True,
        )
        raise typer.Exit(1)


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


@absences_app.command("import")
def import_absences(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="A .json or .csv file"),
    source: str = typer.Option(..., "--source", help="Where the absences come from, e.g. hr"),
    from_date: str | None = typer.Option(None, "--from", help="First day of the range this import replaces"),
    to_date: str | None = typer.Option(None, "--to", help="Last day of the range this import replaces"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Count what the import would do; nothing is written"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Store one source's approved absences from FILE.

    FILE is JSON (a list of rows, or an object with `rows`) or CSV with a header. Each row needs `email`,
    `start_date` and `end_date` (ISO dates, the first and last day away); `start_half_day` and `end_half_day`
    (true or false) mark an absence that starts or ends at midday. Export approved absences only: a row whose
    `status` is not `approved` is skipped. Every other column, such as a reason, a type of leave or a comment,
    stays on this computer and is never sent. The file decides how much is stored, a whole history or a plan
    ahead: without --from and --to it replaces every absence the source holds, with them only the absences that
    overlap that range, and rows outside the range are skipped. Nothing is deleted on its own. At most 20,000
    rows a call; import a longer history one range at a time. --dry-run shows the counts and writes nothing.
    """
    rows, file_from, file_to = read_absences_file(file)
    from_date, to_date = resolve_range(from_date, to_date, file_from, file_to)
    require_range_support(from_date, to_date)
    resp = api_put(
        f"/api/admin/directory/sources/{quote(source, safe='')}/absences",
        json={"rows": rows, "dry_run": dry_run, "from_date": from_date, "to_date": to_date},
        timeout=300.0,
    )
    if resp.status_code != 200:
        _fail(resp)
    report(
        resp.json(),
        as_json,
        f"agnes admin directory absences import {shlex.quote(str(file))} --source {shlex.quote(source)}"
        + range_flags(from_date, to_date),
    )


def range_flags(from_date: str | None, to_date: str | None) -> str:
    flags = [f"--from {shlex.quote(from_date)}" if from_date else "", f"--to {shlex.quote(to_date)}" if to_date else ""]
    return "".join(f" {flag}" for flag in flags if flag)


def _range(body: dict) -> str:
    if not (body.get("from_date") or body.get("to_date")):
        return ""
    return f" ({body.get('from_date') or 'start'} to {body.get('to_date') or 'end'})"


def report(body: dict, as_json: bool, rerun: str) -> None:
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    verb = "Would store" if body["dry_run"] else "Stored"
    typer.echo(
        f"{verb} {_count(body['stored'], 'absence', 'absences')} for {body['source']}{_range(body)}; "
        f"{body['removed']} removed."
    )
    if body["outside_range"]:
        typer.echo(f"  {_count(body['outside_range'], 'row', 'rows')} outside the range, skipped.")
    if body["not_approved"]:
        typer.echo(f"  {_count(body['not_approved'], 'row', 'rows')} not approved, skipped.")
    if body["unmatched"]:
        shown = body.get("unmatched_emails")
        suffix = ":" if shown else "."
        typer.echo(f"  {_count(body['unmatched'], 'email', 'emails')} the directory does not know, skipped{suffix}")
        for email in shown or []:
            typer.echo(f"    {email}")
        hidden = body["unmatched"] - len(shown or [])
        if shown and hidden > 0:
            typer.echo(f"    … and {hidden} more (use --json)")
    if body["dry_run"]:
        typer.echo(f"Import for real with: {rerun}")
