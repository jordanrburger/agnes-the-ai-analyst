from __future__ import annotations

import json
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get
from cli.error_render import render_error

admin_user_app = typer.Typer(help="One user's data on this instance", no_args_is_help=True)
admin_user_memory_app = typer.Typer(help="Count or erase one user's personal memory.", no_args_is_help=True)
admin_user_app.add_typer(admin_user_memory_app, name="memory")


def _fail(resp) -> None:
    if resp.status_code == 501:
        typer.echo(
            "This command needs the Postgres app-state backend — this instance still runs the frozen DuckDB backend.",
            err=True,
        )
        raise typer.Exit(1)
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = resp.text
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


@admin_user_memory_app.command("summary")
def summary(
    user_id: str = typer.Argument(..., help="User id"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Count one user's Memory Notes by state, with the time of the last write.

    Counts active notes, notes waiting for them and removed notes. Never shows the text.
    """
    resp = api_get(f"/api/admin/users/{quote(user_id, safe='')}/memory/summary")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo(
        f"{user_id}: {data['active']} active, {data['waiting']} waiting, {data['retired']} removed; "
        f"last write {data.get('last_write') or 'never'}"
    )


@admin_user_memory_app.command("erase")
def erase(
    user_id: str = typer.Argument(..., help="User id"),
    yes: bool = typer.Option(False, "--yes", help="Confirm the erase; it cannot be undone"),
):
    """Erase one user's personal memory for good.

    Notes an agent's owner shared stay with that agent.
    """
    if not yes:
        typer.echo("Erasing personal memory cannot be undone; pass --yes to confirm.", err=True)
        raise typer.Exit(2)
    resp = api_delete(f"/api/admin/users/{quote(user_id, safe='')}/memory")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Personal memory of {user_id} erased.")
