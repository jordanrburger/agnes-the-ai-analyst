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
there is nothing a `--scope local` could mean here. Human output ends with
``source: server``, matching every other server-only read (`agnes chat
sessions`, `agnes artifact list`); machine (`--json`) output never carries it.
"""

from __future__ import annotations

import json as json_lib
import re

import typer

from cli.client import api_get, error_detail

changelog_app = typer.Typer(
    name="changelog",
    help="Show what's new in this Agnes instance — recent product changes from the server (server-only; no --scope).",
    invoke_without_command=True,
)

#: Mirrors app.api.whats_new's own default/cap so the CLI's --help is honest
#: about what the server will actually do with an out-of-range --limit.
DEFAULT_LIMIT = 5


@changelog_app.callback(invoke_without_command=True)
def changelog(
    limit: int | None = typer.Option(
        None,
        "--limit",
        help=f"Number of versions to show (server caps at 20). Default: all newer than --since, else {DEFAULT_LIMIT}.",
    ),
    since: str | None = typer.Option(
        None,
        "--since",
        help="Only versions newer than this one — e.g. the version a self-upgrade just moved you from.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Print recent entries from the server's product changelog."""
    params: dict = {}
    if limit is not None:
        params["limit"] = limit
    if since is not None:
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
        typer.echo("source: server")
        return

    for v in versions:
        label = "Unreleased" if v.get("is_build") else v.get("version", "?")
        date = f" ({v['date']})" if v.get("date") else ""
        typer.echo(f"## {label}{date}")
        for section in v.get("sections", []):
            for entry in section.get("entries", []):
                marker = "BREAKING: " if entry.get("breaking") else ""
                headline = _strip_markdown(entry.get("headline", ""))
                typer.echo(f"  - {marker}{headline}")
                detail = _compact_detail(entry.get("detail", ""))
                if detail:
                    typer.echo(f"      {detail}")
        typer.echo("")
    typer.echo("source: server")


#: Cap a printed detail line so one verbose entry can't scroll the rest of
#: the (already-short, 5-versions-by-default) listing off screen.
_MAX_DETAIL_LEN = 200

# `[text](url)` -> `text (url)` — a terminal can't follow a Markdown link,
# so both halves stay visible as plain text.
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
# `**bold**` / `__bold__` — double-marker emphasis. Matched (and dropped)
# BEFORE the single-marker pattern below, so `**bold**` doesn't leave a
# stray single `*` on each side once the outer pair is stripped.
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
# `*italic*` — single-asterisk emphasis. Deliberately NOT matching single
# `_italic_`: changelog prose is full of `SNAKE_CASE_IDENTIFIERS` and
# `env_var_names`, and guessing which underscore pairs are Markdown emphasis
# vs. part of an identifier is not worth the risk of mangling one.
_MD_ITALIC_RE = re.compile(r"\*(.+?)\*")


def _strip_markdown(text: str) -> str:
    """Render a changelog entry's authored Markdown as plain terminal text.

    Backticked code is left untouched — the backticks themselves read fine
    as literal characters in a terminal, and CHANGELOG entries lean on them
    for identifiers/flags/paths that should stay visually set off."""
    text = _MD_LINK_RE.sub(lambda m: f"{m.group(1)} ({m.group(2)})", text)
    text = _MD_BOLD_RE.sub(lambda m: m.group(1) or m.group(2), text)
    text = _MD_ITALIC_RE.sub(lambda m: m.group(1), text)
    return text


def _compact_detail(detail: str) -> str:
    """Plain-text, single-line, length-capped rendering of an entry's
    detail — the terminal has no Markdown renderer, so this strips
    Markdown emphasis/links and collapses whitespace/newlines rather than
    showing raw multi-line source."""
    flat = " ".join(_strip_markdown(detail).split())
    if len(flat) > _MAX_DETAIL_LEN:
        flat = flat[: _MAX_DETAIL_LEN - 1].rstrip() + "…"
    return flat
