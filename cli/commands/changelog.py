"""``agnes changelog`` — show recent product changes from the server.

Reads ``GET /api/whats-new`` (`app/api/whats_new.py`, itself a thin wrapper
over `app/whats_new.py`'s parse of the bundled ``CHANGELOG.md`` + pending
``changelog.d/`` fragments) — the same content the `/whats-new` web page
renders. The natural companion to a CLI self-upgrade: `agnes update` and
`agnes statusline` point here (via `cli/upgrade_status.py`'s recorded
before/after version) once the CLI has just upgraded itself, so the analyst
can see what changed.

Server-only read (see "Server-only reads" in
``.claude/skills/agnes-conventions/references/command-ux.md``): the product
changelog is the server's own shipped history, not local workspace data —
there is nothing a `--scope local` could mean here.
"""

from __future__ import annotations

import json as json_lib

import typer

from cli.client import api_get, error_detail

changelog_app = typer.Typer(
    name="changelog",
    help="Show what's new in this Agnes instance — recent product changes from the server.",
    invoke_without_command=True,
)

#: Mirrors app.api.whats_new's own default/cap so the CLI's --help is honest
#: about what the server will actually do with an out-of-range --limit.
DEFAULT_LIMIT = 5


@changelog_app.callback(invoke_without_command=True)
def changelog(
    limit: int = typer.Option(DEFAULT_LIMIT, "--limit", help="Number of versions to show (server caps at 20)."),
    since: str | None = typer.Option(
        None,
        "--since",
        help="Only versions newer than this one — e.g. the version a self-upgrade just moved you from.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Print recent entries from the server's product changelog."""
    params: dict = {"limit": limit}
    if since:
        params["since"] = since

    # No try/except here: `api_get` raises `AgnesTransportError` on a
    # network failure, which the top-level Typer handler (`cli/main.py`)
    # already catches and renders — the same contract every other command
    # relies on.
    resp = api_get("/api/whats-new", params=params)

    if resp.status_code >= 400:
        typer.echo(f"Error: {error_detail(resp)}", err=True)
        raise typer.Exit(1)

    data = resp.json()

    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return

    versions = data.get("versions", [])
    if not versions:
        suffix = f" since {since}" if since else ""
        typer.echo(f"No changelog entries{suffix}.")
        return

    for v in versions:
        label = "Unreleased" if v.get("is_build") else v.get("version", "?")
        date = f" ({v['date']})" if v.get("date") else ""
        typer.echo(f"## {label}{date}")
        for section in v.get("sections", []):
            for entry in section.get("entries", []):
                marker = "BREAKING: " if entry.get("breaking") else ""
                typer.echo(f"  - {marker}{entry.get('headline', '')}")
        typer.echo("")
