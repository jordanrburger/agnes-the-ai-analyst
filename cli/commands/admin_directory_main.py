from __future__ import annotations

import json

import typer

from cli.client import api_get, api_post, api_put
from cli.commands.admin_directory_source import _fail

BASE = "/api/admin/directory/main-source"

main_source_app = typer.Typer(help="Admin: the source that decides who is in the directory.")


def _people(count: int) -> str:
    return f"{count} person" if count == 1 else f"{count} people"


def _listed(label: str, emails: list[str], total: int, *, cap: int = 20) -> None:
    for email in emails[:cap]:
        typer.echo(f"  {label}: {email}")
    if total > min(len(emails), cap):
        typer.echo(f"  … and {total - min(len(emails), cap)} more (use --json for the list)")


def _group_lines(plan: dict) -> list[tuple[str, dict]]:
    groups = [
        ("leaving", "{} leave the directory"),
        ("edited_leaving", "{} with an admin edit leave the directory too; the edit stays on the record"),
        ("returning", "{} come back to the directory"),
        ("departures", "{}'s departure changes"),
        ("primary_emails", "{} get a new primary email the next time the main source sends them"),
    ]
    lines = []
    for key, template in groups:
        group = plan[key]
        if group["count"]:
            lines.append((template.format(_people(group["count"])), group))
    return lines


def _print_plan(plan: dict) -> None:
    current = plan["current"] or "none"
    target = plan["source"] or "none"
    typer.echo(f"Main source: {current} -> {target}")
    lines = _group_lines(plan)
    if not lines:
        typer.echo("Nothing changes for anyone.")
    for text, group in lines:
        typer.echo(text)
        _listed("person", [p["email"] for p in group["sample"]], group["count"])
    typer.echo(f"Plan id: {plan['plan_id']}")


def _error_code(resp) -> str | None:
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        return None
    return detail.get("error") if isinstance(detail, dict) else None


def _target(source: str | None, none: bool) -> str | None:
    if none == (source is not None):
        typer.echo("Error: give exactly one of SOURCE or --none.", err=True)
        raise typer.Exit(1)
    return None if none else source


def _preview(target: str | None) -> dict:
    resp = api_post(f"{BASE}/preview", json={"source": target})
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


@main_source_app.command("show")
def show(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Show the main source and the sources that can become it.

    The main source lives only on the server, so there is no local copy to choose;
    the output ends with `source: server`.
    """
    resp = api_get(BASE)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Main source: {body['source'] or 'none'}")
    for row in body["eligible"]:
        typer.echo(f"  can be the main source: {row['source']} ({row['kind']}, {_people(row['people'])})")
    typer.echo("source: server")


@main_source_app.command("preview")
def preview(
    source: str | None = typer.Argument(None, help="The source to preview as the main source"),
    none: bool = typer.Option(False, "--none", help="Preview having no main source"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show what a main source would change, and write nothing.

    The directory lives only on the server, so there is no local copy to choose;
    the output ends with `source: server`.
    """
    plan = _preview(_target(source, none))
    if as_json:
        typer.echo(json.dumps(plan, indent=2))
        return
    _print_plan(plan)
    typer.echo("source: server")


@main_source_app.command("set")
def set_main_source(
    source: str | None = typer.Argument(None, help="The source to make the main source"),
    none: bool = typer.Option(False, "--none", help="Drop the main source"),
    yes: bool = typer.Option(False, "--yes", help="Apply without asking"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Make a source the main source, after showing what it changes.

    The main source decides who is listed, who has left and which email is primary. With --json the plan is
    printed as JSON before the question; --yes skips the question.
    """
    target = _target(source, none)
    plan = _preview(target)
    if not as_json:
        _print_plan(plan)
    elif not yes:
        typer.echo(json.dumps(plan, indent=2))
    if not yes and not typer.confirm("Apply this?"):
        raise typer.Exit(1)
    resp = api_put(BASE, json={"source": target, "plan_id": plan["plan_id"]})
    if resp.status_code == 409 and _error_code(resp) == "main_source_plan_stale":
        typer.echo("Something changed since the preview; run the command again.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    done = resp.json()
    if as_json:
        typer.echo(json.dumps(done, indent=2))
        return
    typer.echo(f"The main source is now {done['source'] or 'none'}.")
