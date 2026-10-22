from __future__ import annotations

import json

import typer

from cli.client import api_get

directory_app = typer.Typer(help="Who sits where in the company and who reports to whom.")


def _fail(resp) -> None:
    try:
        body = resp.json()
        detail = body.get("detail") or body.get("error") or resp.text
        msg = detail.get("error") if isinstance(detail, dict) else detail
        paths = detail.get("paths") if isinstance(detail, dict) else None
    except (ValueError, AttributeError):
        msg, paths = resp.text, None
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    for path in paths or []:
        typer.echo(f"  {' / '.join(path)}", err=True)
    if paths:
        typer.echo('Name the unit by its path, e.g. agnes directory unit "Sales / Operations".', err=True)
    raise typer.Exit(1)


def _card(card: dict) -> str:
    name = card.get("name") or card.get("email")
    parts = [name]
    if card.get("title"):
        parts.append(card["title"])
    if card.get("unit"):
        parts.append(card["unit"])
    return " · ".join(parts)


@directory_app.command("person")
def person(
    email: str | None = typer.Argument(None, help="Whose card; your own when left out"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show where a person sits: unit, manager, title and direct reports."""
    resp = api_get("/api/directory/person", params={"email": email} if email else None)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(_card(body))
    if not body.get("in_directory"):
        typer.echo("  not in the imported directory")
    if body.get("unit_path"):
        typer.echo(f"  unit: {' / '.join(body['unit_path'])}")
    if body.get("manager"):
        typer.echo(f"  reports to: {_card(body['manager'])}")
    for report in body.get("reports") or []:
        typer.echo(f"  direct report: {_card(report)}")


@directory_app.command("unit")
def unit(
    name: str = typer.Argument(..., help="The unit's name, or its path with ' / ' between levels"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show one unit: its place in the tree, its sub-units and its people."""
    resp = api_get("/api/directory/unit", params={"name": name})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"{' / '.join(body['unit_path'])} ({body['member_count']} people in it or below)")
    for sub in body.get("sub_units") or []:
        typer.echo(f"  sub-unit: {sub}")
    for member in body.get("members") or []:
        typer.echo(f"  {_card(member)}")
