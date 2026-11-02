from __future__ import annotations

import json

import typer

from cli.client import api_post
from cli.error_render import render_error

notes_app = typer.Typer(help="Screen automatically saved personal notes (admin only).", no_args_is_help=True)

SCREEN_TIMEOUT_S = 900.0


def _fail(resp) -> None:
    if resp.status_code == 501:
        typer.echo(
            "This command needs the Postgres app-state backend — this instance still runs the frozen DuckDB backend.",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code == 404:
        typer.echo(
            "The sensitive note screen is off on this instance; an admin turns on "
            "personal_notes_sensitive_screen in /admin/server-config.",
            err=True,
        )
        raise typer.Exit(1)
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = resp.text
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


def _counts(title: str, counts: dict[str, int]) -> None:
    typer.echo(f"{title}:")
    if not counts:
        typer.echo("  none")
    for key, count in counts.items():
        typer.echo(f"  {key}: {count}")


@notes_app.command("screen")
def screen(
    before: str = typer.Option(..., "--before", help="ISO 8601 time with zone, e.g. 2026-10-28T22:40:49Z"),
    label: bool = typer.Option(False, "--label", help="Label every screened note with the model (spends)"),
    archive: bool = typer.Option(
        False, "--archive", help="Take notes the model labelled sensitive out of use; needs --label"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Archive nothing, even with --archive"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Screen automatically saved personal notes for sensitive topics.

    Walks the notes personal capture saved before --before; notes people typed
    themselves are never screened. Without --label only the free term screens run:
    their hits are counted, and the answer says what labelling every note would
    cost. Only a note the model labels sensitive is flagged and can be archived.
    Shows counts by category and by owner, never a note's text.
    """
    if archive and not label:
        typer.echo("--archive needs --label: only a note the model labels sensitive is archived.", err=True)
        raise typer.Exit(2)
    resp = api_post(
        "/api/admin/memory/notes/screen",
        json={"before": before, "label": label, "archive": archive, "dry_run": dry_run},
        timeout=SCREEN_TIMEOUT_S,
    )
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    labelling = data["labelling"]
    typer.echo(f"Screened {data['screened']} notes saved automatically before {data['before']}.")
    _counts("Term screen hits (counted only, never archived on their own)", data["term_hits"])
    if labelling["ran"]:
        typer.echo(f"Labelled {labelling['notes']} notes with {labelling['model']}; {labelling['failed']} failed.")
        typer.echo(f"Flagged {data['flagged']}.")
        _counts("By category", data["categories"])
        _counts("By owner", data["owners"])
    elif labelling["notes"]:
        cost = labelling["estimated_usd"]
        priced = f"about ${cost:.4f} with {labelling['model']}" if cost is not None else "no model configured"
        typer.echo(f"Labelling {labelling['notes']} notes: {priced}. Pass --label to spend it.")
    if data["dry_run"]:
        typer.echo("Dry run: nothing archived.")
    elif archive:
        typer.echo(f"Archived {data['archived']}; told {data['notified_owners']} owners.")
