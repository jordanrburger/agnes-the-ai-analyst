from __future__ import annotations

import csv
import json
import sys
from enum import StrEnum
from urllib.parse import quote

import typer

from cli import client
from cli.lib.terminal_text import terminal_plain

sessions_app = typer.Typer(help="Your sessions: how sensitive each one was rated.", no_args_is_help=True)

_OWN = "/api/me/sessions/ratings"
_ALL = "/api/admin/session-analysis/sensitivity/ratings"
_OWN_HISTORY = "/api/me/sessions/ratings/history"
_HISTORY = "/api/admin/session-analysis/sensitivity/history"
_BACKFILL = "/api/admin/session-analysis/sensitivity/backfill"


class RatedSource(StrEnum):
    analyst = "analyst"
    chat = "chat"


def _fail(resp, context: str) -> None:
    detail = client.error_detail(resp)
    if resp.status_code == 404 and "session_sensitivity_disabled" in detail:
        typer.echo(f"[err] {context}: this server does not rate session sensitivity", err=True)
    elif resp.status_code == 404 and "rating_not_found" in detail:
        typer.echo(
            f"[err] {context}: no rating of yours has that id; list yours with `agnes sessions ratings`", err=True
        )
    elif resp.status_code == 403:
        typer.echo(f"[err] {context}: needs a super admin while super admin mode is on", err=True)
    else:
        typer.echo(_one_line(f"[err] {context}: server returned {resp.status_code}: {detail}"), err=True)
    raise typer.Exit(1)


def _one_line(text: str) -> str:
    return terminal_plain(text).replace("\t", "\\u0009").replace("\n", "\\u000a")


def _scores(categories: dict) -> str:
    parts = [
        f"{name} {entry.get('score') if entry.get('score') is not None else '-'} ({entry.get('decision') or '-'})"
        for name, entry in sorted(categories.items())
    ]
    return ", ".join(parts) or "-"


_CSV_COLUMNS = (
    "id",
    "rated_at",
    "source",
    "thread_id",
    "user_id",
    "provider",
    "status",
    "decision",
    "categories",
    "versions",
)
_CSV_PAGE = 200


def _csv_cell(column: str, value):
    if column in ("categories", "versions"):
        return json.dumps(value or {}, separators=(",", ":"), sort_keys=True)
    if value is None:
        return ""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def _write_history_csv(path: str, params: dict) -> None:
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(_CSV_COLUMNS)
    cursor = None
    while True:
        resp = client.api_get(path, params={**params, "limit": _CSV_PAGE, **({"cursor": cursor} if cursor else {})})
        if resp.status_code != 200:
            _fail(resp, "sessions ratings")
        body = resp.json()
        for row in body.get("rows") or []:
            writer.writerow([_csv_cell(column, row.get(column)) for column in _CSV_COLUMNS])
        cursor = body.get("next_cursor")
        if not cursor:
            break
    typer.echo("source: server", err=True)


@sessions_app.command("ratings")
def ratings(
    all_sessions: bool = typer.Option(False, "--all", help="Every session's rating (super admin only)."),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    offset: int = typer.Option(0, "--offset", min=0),
    cursor: str = typer.Option(None, "--cursor", help="With --history: the next page, from the previous output."),
    as_json: bool = typer.Option(False, "--json"),
    history: bool = typer.Option(
        False, "--history", help="Earlier ratings of your sessions; with --all, of every session (super admin only)."
    ),
    source: RatedSource | None = typer.Option(
        None, "--source", help="With --history: only this source (analyst or chat)."
    ),
    thread: str = typer.Option(None, "--thread", help="With --history: only this thread; needs --source."),
    as_csv: bool = typer.Option(False, "--csv", help="With --history: every matching row as CSV."),
) -> None:
    """List rated sessions with their scores, decisions and rating dates.

    Each row also names the provider and versions. Your own sessions by default (`GET /api/me/sessions/ratings`); `--all` lists every session
    (`GET /api/admin/session-analysis/sensitivity/ratings`, super admin only); `--history` lists the earlier
    ratings of your own sessions, newest first (`GET /api/me/sessions/ratings/history`), and with `--all`
    of every session (`GET /api/admin/session-analysis/sensitivity/history`, super admin only); `--csv`
    writes them all as a spreadsheet. Server-only: the
    ratings live on the server. Output ends with `source: server`.
    """
    bad = (
        (not history and (source or thread or as_csv), "--source, --thread and --csv need --history"),
        (as_csv and as_json, "--csv and --json do not combine"),
        (as_csv and (offset or cursor), "--csv always starts at the first row"),
        (not history and cursor, "--cursor needs --history"),
        (history and offset, "--history pages with --cursor, not --offset"),
    )
    for refused, message in bad:
        if refused:
            typer.echo(f"[err] sessions ratings: {message}", err=True)
            raise typer.Exit(2)
    filters = {k: v for k, v in (("source", source), ("thread_id", thread)) if v}
    if as_csv:
        _write_history_csv(_HISTORY if all_sessions else _OWN_HISTORY, filters)
        return
    page = ({"cursor": cursor} if cursor else {}) if history else {"offset": offset}
    resp = client.api_get(
        (_HISTORY if all_sessions else _OWN_HISTORY) if history else _ALL if all_sessions else _OWN,
        params={"limit": limit, **page, **filters},
    )
    if resp.status_code != 200:
        _fail(resp, "sessions ratings")
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body.get("rows") or []
    if not rows:
        typer.echo("No rated sessions.")
    for row in rows:
        owner = f" {row.get('user_id')}" if all_sessions else ""
        prefix = f"{row.get('id')}  " if history else ""
        typer.echo(
            _one_line(
                f"{prefix}{row.get('rated_at') or '-'}  {row.get('source')}/{row.get('thread_id')}{owner}  "
                f"{row.get('decision')}  {row.get('provider') or '-'}  {_scores(row.get('categories') or {})}"
            )
        )
    shown = body.get("offset", 0) + len(rows)
    if history and body.get("next_cursor"):
        typer.echo(_one_line(f"More rows; pass --cursor {body['next_cursor']} for more."))
    elif shown < body.get("total", 0):
        typer.echo(f"{shown} of {body.get('total')} shown; pass --offset {shown} for more.")
    typer.echo("source: server")


def sensitivity_backfill(
    start: str = typer.Option(..., "--from", help="Rate sessions whose conversation ended at or after this time."),
    end: str = typer.Option(..., "--to", help="Rate sessions whose conversation ended at or before this time."),
    yes: bool = typer.Option(False, "--yes", help="Run without asking after the estimate."),
) -> None:
    """Rate the sessions whose conversation ended between --from and --to (at most 366 days).

    Shows how many sessions and chunks the run covers and, for the built-in provider, the estimated cost
    (`POST /api/admin/session-analysis/sensitivity/backfill/estimate`), then asks before it queues the run
    (`POST /api/admin/session-analysis/sensitivity/backfill`). Super admin only.
    """
    window = {"from": start, "to": end}
    resp = client.api_post(f"{_BACKFILL}/estimate", json=window)
    if resp.status_code != 200:
        _fail(resp, "sensitivity-backfill")
    estimate = resp.json()
    cost = estimate.get("estimated_usd")
    cost_text = f"about ${cost:.2f}" if isinstance(cost, (int, float)) else "not estimated for this provider"
    typer.echo(
        _one_line(
            f"{estimate.get('sessions', 0)} sessions, about {estimate.get('chunks_estimate', 0)} chunks, "
            f"provider {estimate.get('provider')}, cost {cost_text}."
        )
    )
    if not yes and not typer.confirm("Queue the rating?", default=False):
        raise typer.Exit(1)
    resp = client.api_post(_BACKFILL, json=window)
    if resp.status_code != 200:
        _fail(resp, "sensitivity-backfill")
    result = resp.json()
    if result.get("status") == "already_queued":
        typer.echo(_one_line(f"Rating these sessions is already queued (job {result.get('job_id')})."))
    else:
        typer.echo(
            _one_line(
                f"Rating queued (job {result.get('job_id')}). "
                "It continues by itself until every session in the range is rated."
            )
        )


@sessions_app.command("report")
def report(
    thread_id: str = typer.Argument(..., help="Thread id from `sessions ratings`; `chat/<id>` names a chat."),
    source: RatedSource = typer.Option(RatedSource.analyst, "--source", help="Session or chat."),
    reason: str = typer.Option(..., "-m", "--reason", help="What is wrong with the rating."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Report that the rating of one of your own sessions or chats is wrong.

    Files an issue that administrators with transcript access read
    (`POST /api/me/sessions/ratings/{source}/{thread_id}/report`). Server-only: the ratings live on the
    server. Output ends with `source: server`.
    """
    prefix, _, rest = thread_id.partition("/")
    if prefix in RatedSource.__members__ and rest:
        source, thread_id = RatedSource(prefix), rest
    resp = client.api_post(
        f"{_OWN}/{source.value}/{quote(thread_id, safe='')}/report",
        json={"reason": reason},
        headers={"X-Agnes-Client": "cli"},
    )
    if resp.status_code != 201:
        _fail(resp, "sessions report")
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(_one_line(f"Filed #{body['number']} ({body['id']})"))
    typer.echo(_one_line(f"Follow it: agnes issue show {body['number']}"))
    typer.echo("source: server")
