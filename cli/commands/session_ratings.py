from __future__ import annotations

import json
from enum import StrEnum

import typer

from cli import client

sessions_app = typer.Typer(help="Your sessions: how sensitive each one was rated.", no_args_is_help=True)

_OWN = "/api/me/sessions/ratings"
_ALL = "/api/admin/session-analysis/sensitivity/ratings"
_BACKFILL = "/api/admin/session-analysis/sensitivity/backfill"


class RatedSource(StrEnum):
    analyst = "analyst"
    chat = "chat"


def _fail(resp, context: str) -> None:
    detail = client.error_detail(resp)
    if resp.status_code == 404 and "session_sensitivity_disabled" in detail:
        typer.echo(f"[err] {context}: this server does not rate session sensitivity", err=True)
    elif resp.status_code == 404 and "rating_not_found" in detail:
        typer.echo(f"[err] {context}: no rating of yours has that id; list yours with `agnes sessions ratings`", err=True)
    elif resp.status_code == 403:
        typer.echo(f"[err] {context}: needs a super admin while super admin mode is on", err=True)
    else:
        typer.echo(f"[err] {context}: server returned {resp.status_code}: {detail}", err=True)
    raise typer.Exit(1)


def _scores(categories: dict) -> str:
    parts = [
        f"{name} {entry.get('score') if entry.get('score') is not None else '-'} ({entry.get('decision') or '-'})"
        for name, entry in sorted(categories.items())
    ]
    return ", ".join(parts) or "-"


@sessions_app.command("ratings")
def ratings(
    all_sessions: bool = typer.Option(False, "--all", help="Every session's rating (super admin only)."),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    offset: int = typer.Option(0, "--offset", min=0),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List rated sessions with their scores, decisions and rating dates.

    Each row also names the provider and versions. Your own sessions by default (`GET /api/me/sessions/ratings`); `--all` lists every session
    (`GET /api/admin/session-analysis/sensitivity/ratings`, super admin only). Server-only: the
    ratings live on the server. Output ends with `source: server`.
    """
    resp = client.api_get(_ALL if all_sessions else _OWN, params={"limit": limit, "offset": offset})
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
        typer.echo(
            f"{row.get('rated_at') or '-'}  {row.get('thread_id')}{owner}  {row.get('decision')}  "
            f"{row.get('provider') or '-'}  {_scores(row.get('categories') or {})}"
        )
    shown = body.get("offset", 0) + len(rows)
    if shown < body.get("total", 0):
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
        f"{estimate.get('sessions', 0)} sessions, about {estimate.get('chunks_estimate', 0)} chunks, "
        f"provider {estimate.get('provider')}, cost {cost_text}."
    )
    if not yes and not typer.confirm("Queue the rating?", default=False):
        raise typer.Exit(1)
    resp = client.api_post(_BACKFILL, json=window)
    if resp.status_code != 200:
        _fail(resp, "sensitivity-backfill")
    result = resp.json()
    if result.get("status") == "already_queued":
        typer.echo(f"Rating these sessions is already queued (job {result.get('job_id')}).")
    else:
        typer.echo(
            f"Rating queued (job {result.get('job_id')}). It continues by itself until every session in the range is rated."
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
        f"{_OWN}/{source.value}/{thread_id}/report", json={"reason": reason}, headers={"X-Agnes-Client": "cli"}
    )
    if resp.status_code != 201:
        _fail(resp, "sessions report")
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Filed #{body['number']} ({body['id']})")
    typer.echo(f"Follow it: agnes issue show {body['number']}")
    typer.echo("source: server")
