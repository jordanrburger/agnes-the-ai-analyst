"""`agnes admin issue …` — the issue-report queue: list, show, reply, resolve, await-reporter, unlink.

Same split as `semantic-model feedback` (any signed-in user files a report)
vs `admin semantic feedback` (the admin works the queue): `agnes issue …`
(`cli/commands/issue.py`) is a caller's own reports, this group is every
report, across every reporter.

    admin issue list             GET  /api/admin/issues
    admin issue show ID          GET  /api/issues/{id}
    admin issue reply ID TEXT    POST /api/issues/{id}/comments
    admin issue resolve ID       POST /api/admin/issues/{id}/resolve
    admin issue await-reporter ID POST /api/admin/issues/{id}/awaiting-reporter
    admin issue unlink ID        POST /api/admin/issues/{id}/unlink-external
    admin issue rubric show      GET  /api/admin/issue-triage/rubric
    admin issue rubric set FILE  PUT  /api/admin/issue-triage/rubric
    admin issue triage-health    GET  /api/admin/issue-triage/health
    admin issue triage-history   GET  /api/admin/issue-triage/history

ID is `42`, `#42`, `iss_…`, or the support tracker's key (`TEAG-123`,
case-insensitive) — every subcommand accepts any of them, because one
resolver (`IssueReportsPgRepository.get`) serves every surface.
"""

from __future__ import annotations

import json
from pathlib import Path

import typer

from cli import issue_status_filter
from cli.client import api_get, api_post, api_put, error_detail_object
from cli.commands.admin_issue_connector import admin_issue_connector_app
from cli.error_render import render_error
from cli.fixed_width import column_width, fixed_width_cell, fixed_width_row
from cli.issue_render import comment_author as _comment_author
from cli.issue_render import header_line as _header_line
from cli.issue_render import reporter_name
from cli.lib.terminal_text import terminal_plain
from cli.lib.user_input import decode_user_text
from cli.query_hints import issue_not_found_hint

admin_issue_app = typer.Typer(help="Issue reports from users: the queue, replies, resolution", no_args_is_help=True)

_QUEUE_PATH = "/api/admin/issues"
_ISSUES_PATH = "/api/issues"
_CLIENT_HEADER = {"X-Agnes-Client": "cli"}


def _fail(resp) -> None:
    """Render an HTTP error response and exit non-zero — same shape as
    `cli.commands.issue._fail` (duplicated rather than imported: the two
    groups are deliberately independent modules, same as `semantic_model.py`
    / `admin_semantic.py`'s own pair of `_fail_needs_postgres` helpers)."""
    if resp.status_code == 501:
        typer.echo(
            "This command needs the Postgres app-state backend — this instance still runs the frozen "
            "DuckDB backend. Migrate it (see docs/migrations.md) to use the issue queue.",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code == 404:
        typer.echo(issue_not_found_hint(), err=True)
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 — error rendering must not itself crash
        body = resp.text
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


def _ref(issue_id: str) -> str:
    """Same normalization as `cli/commands/issue.py::_ref` — see the reasoning
    there. Strip a typed leading `#`, then percent-encode, because a tracker
    key's alphabet is the tracker's and an unencoded `?` or `#` in one
    re-shapes the request instead of naming a report."""
    from urllib.parse import quote

    return quote(issue_id.strip().lstrip("#"), safe="")


def _display_ref(ref: str) -> str:
    return f"#{ref}" if ref.isdigit() else ref


@admin_issue_app.command("list")
def list_queue(
    status: str = typer.Option(issue_status_filter.DEFAULT, "--status", help=issue_status_filter.HELP),
    limit: int = typer.Option(100, "--limit", min=1, help="Max rows to show"),
    search: str | None = typer.Option(
        None, "--search", help="Only reports whose title, message or reporter holds every word, or #N"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Every issue report, across every reporter (admin only)."""
    resp = issue_status_filter.get(api_get, _QUEUE_PATH, status, limit, search)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return

    rows = body.get("data", [])
    if not rows:
        typer.echo("No reports match the search." if search else "No issues in the queue.")
        return

    teamed = any(r.get("responder") for r in rows)
    number_width = column_width(5, (r.get("number") for r in rows)) + 1
    widths = (number_width, 11, 17, *((17,) if teamed else ()), 9, 28)
    team_header = ("TEAM",) if teamed else ()
    typer.echo(fixed_width_row(widths, "#", "TICKET", "CATEGORY", *team_header, "STATUS", "REPORTER", "TITLE"))
    for r in rows:
        reporter = reporter_name(r)
        team = ((r.get("responder") or {}).get("name"),) if teamed else ()
        typer.echo(
            fixed_width_row(
                widths,
                f"#{r.get('number')}",
                r.get("external_key"),
                r.get("external_category"),
                *team,
                r.get("status"),
                reporter,
                r.get("title"),
            )
        )
    truncated = body.get("truncated")
    if truncated:
        typer.echo(
            f"… showing {truncated['limit']} of {truncated['total']}: --limit reads at most 500, "
            "narrow the rest with --search or --status"
        )


@admin_issue_app.command("show")
def show_issue(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """One issue report and its comments (any reporter — admin sees every report)."""
    resp = api_get(f"{_ISSUES_PATH}/{_ref(issue_id)}")
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return

    typer.echo(_header_line(row))
    if row.get("body"):
        typer.echo("")
        typer.echo(row["body"])
    comments = row.get("comments") or []
    typer.echo("")
    typer.echo(f"--- {len(comments)} comment{'' if len(comments) == 1 else 's'}")
    for c in comments:
        typer.echo(f"[{c.get('author_kind')}] {_comment_author(c)} {c.get('created_at')}")
        typer.echo(f"  {c.get('body')}")


@admin_issue_app.command("reply")
def reply(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    text: str = typer.Argument(..., metavar="TEXT", help="Reply text"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Reply to a user's issue report.

    Posts to the same comment thread `agnes issue show` reads.
    """
    ref = _ref(issue_id)
    resp = api_post(f"{_ISSUES_PATH}/{ref}/comments", json={"body": text}, headers=_CLIENT_HEADER)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Reply added to {_display_ref(ref)}")


@admin_issue_app.command("resolve")
def resolve(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    note: str | None = typer.Option(None, "--note", help="What was done about it — recorded on the report"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Mark an issue report resolved, with an optional note."""
    ref = _ref(issue_id)
    resp = api_post(f"{_QUEUE_PATH}/{ref}/resolve", json={"resolution_note": note})
    if resp.status_code == 404:
        typer.echo(f"No issue {issue_id!r}.", err=True)
        typer.echo("  Find it: agnes admin issue list", err=True)
        raise typer.Exit(1)
    # 409 covers two different conflicts and they need different next steps:
    # somebody already resolved it, or a support tracker owns its status.
    if resp.status_code == 409:
        detail = resp.json().get("detail", {})
        typer.echo(detail.get("message", "Could not resolve it."), err=True)
        if detail.get("hint"):
            typer.echo(f"  {detail['hint']}", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"Resolved: #{row.get('number')} by {row.get('resolved_by')}")


@admin_issue_app.command("await-reporter")
def await_reporter(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    undo: bool = typer.Option(False, "--undo", help="Stop waiting and reopen it"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Mark an open issue report as waiting on its reporter, or reopen it."""
    resp = api_post(f"{_QUEUE_PATH}/{_ref(issue_id)}/awaiting-reporter", json={"waiting": not undo})
    if resp.status_code != 200:
        detail = error_detail_object(resp)
        detail = detail if isinstance(detail, dict) else {}
        if resp.status_code == 404 and detail.get("error") == "issue_not_found":
            typer.echo(f"No issue {issue_id!r}.", err=True)
            typer.echo("  Find it: agnes admin issue list", err=True)
            raise typer.Exit(1)
        if resp.status_code == 409 or (resp.status_code == 404 and detail.get("error") == "not_found"):
            typer.echo(detail.get("message", "Could not change it."), err=True)
            raise typer.Exit(1)
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"#{row.get('number')}: {'open' if undo else 'waiting on the reporter'}")


@admin_issue_app.command("unlink")
def unlink_external(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    reason: str = typer.Option(..., "--reason", help="Why the link is being cleared — recorded on the audit trail"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Release a report from the external support tracker that owns its status.

    The recovery when a report is stuck: once `external_key` is set, the
    local Resolve answers `409 externally_managed` everywhere, so a key set
    wrongly — the sender filed against the wrong report, or the tracker was
    decommissioned — left the report unresolvable with SQL as the only way
    out.

    This releases the report rather than severing the link: a tracker that
    still holds the item re-asserts it on its next push, so an unnecessary
    unlink undoes itself. `--reason` is required — it is the only thing the
    audit row can say about why.
    """
    ref = _ref(issue_id)
    resp = api_post(f"{_QUEUE_PATH}/{ref}/unlink-external", json={"reason": reason})
    if resp.status_code == 404:
        typer.echo(f"No issue {issue_id!r}.", err=True)
        typer.echo("  Find it: agnes admin issue list", err=True)
        raise typer.Exit(1)
    # 409 here means the opposite of `resolve`'s: nothing was linked, so
    # nothing was cleared. The hint names the command that does apply.
    if resp.status_code == 409:
        detail = resp.json().get("detail", {})
        typer.echo(detail.get("message", "Nothing to unlink."), err=True)
        if detail.get("hint"):
            typer.echo(f"  {detail['hint']}", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"Unlinked #{row.get('number')} from {row.get('cleared_external_key')}")
    # An unlink deliberately leaves the status alone, so a report the tracker
    # had already resolved stays resolved. Naming Resolve there would send the
    # admin straight into a `409 already_resolved` on the report they just fixed.
    if row.get("status") == "resolved":
        typer.echo("  It stays resolved — unlinking does not reopen it.")
    else:
        typer.echo(f"  It resolves locally again: agnes admin issue resolve {row.get('number')}")


_RUBRIC_PATH = "/api/admin/issue-triage/rubric"

admin_issue_rubric_app = typer.Typer(
    help="Who answers which issue reports: responders and coordinators.", no_args_is_help=True
)
admin_issue_app.add_typer(admin_issue_rubric_app, name="rubric")
admin_issue_app.add_typer(admin_issue_connector_app, name="connector")


def _print_rubric(body: dict) -> None:
    state = f"on since {body.get('enabled_at')}" if body.get("enabled") else "off"
    typer.echo(f"Triage: {state}")
    typer.echo(f"Coordinators group: {body.get('coordinators_group_id') or 'Admin (no group named)'}")
    if body.get("coordinators_description"):
        typer.echo(f"Coordinators also take: {terminal_plain(body['coordinators_description'])}")
    responders = body.get("responders") or []
    if not responders:
        typer.echo("No responders: every report goes to the coordinators.")
        return
    for r in responders:
        where = "support tracker" if r.get("kind") == "support_tracker" else f"group {r.get('group_id')}"
        sensitive = "  (sensitive: never held for an automated answer)" if r.get("sensitive") else ""
        typer.echo(f"{r.get('id'):<20} {where:<30} {r.get('name')}{sensitive}")


def _emit_rubric(resp, as_json: bool) -> None:
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    _print_rubric(body)


@admin_issue_rubric_app.command("show")
def show_rubric(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """Show the issue triage rubric and whether it is on."""
    _emit_rubric(api_get(_RUBRIC_PATH), as_json)


@admin_issue_rubric_app.command("set")
def set_rubric(
    path: Path = typer.Argument(..., exists=True, dir_okay=False, help="JSON file with the whole rubric"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Replace the issue triage rubric with the one in a JSON file.

    The file holds `responders` (each with `id`, `name`, `description`, `kind`
    of `group` or `support_tracker`, `group_id` for a group, and an optional
    `sensitive: true` that sends its reports straight to it, never held for an
    automated answer), an optional `coordinators_group_id`, an optional
    `coordinators_description` of what the coordinators take on purpose, and
    `enabled`.
    Switching it on makes new reports wait for triage; reports filed before
    that are sent as before.
    """
    try:
        rubric = json.loads(decode_user_text(path))
    except (OSError, ValueError) as e:
        typer.echo(f"Could not read {path}: {e}", err=True)
        raise typer.Exit(1) from e
    _emit_rubric(api_put(_RUBRIC_PATH, json=rubric), as_json)


def _percent(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate:.0%}"


def _report_line(r: dict) -> str:
    return f"  #{r['number']:<6} {r['created_at']}  {r['title']}"


@admin_issue_app.command("triage-health")
def triage_health(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """Show open reports per team, triage rates, and reports awaiting triage."""
    resp = api_get("/api/admin/issue-triage/health")
    if resp.status_code == 404:
        typer.echo("Issue triage is off on this instance: turn on the issue_triage switch.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rates = body["rates"]
    typer.echo(f"Triage: {'on' if body.get('enabled') else 'off'}; since {body['since']}")
    typer.echo(
        f"Triaged {rates['triaged']}: unsure {rates['unsure']} ({_percent(rates['unsure_rate'])}), "
        f"failed {rates['failed']} ({_percent(rates['failure_rate'])})"
    )
    typer.echo(f"Waiting for triage: {body['waiting_count']}")
    for r in body["waiting"]:
        typer.echo(_report_line(r))
    for responder in body["responders"]:
        oldest = responder.get("oldest_created_at") or "-"
        typer.echo(f"{responder['name']}: {responder['open']} open, oldest filed {oldest}")
        for r in responder["reports"]:
            typer.echo(_report_line(r))


def _move_line(m: dict) -> str:
    went = f"{m['from_name']} -> {m['to_name']}" if m.get("from_name") else m["to_name"]
    actor = m.get("actor_email") or m.get("actor")
    by = f" by {actor}" if actor else ""
    return f"  {m['created_at']}  #{m['number']:<6} {m['move']:<18} {went}{by}"


@admin_issue_app.command("triage-history")
def triage_history(
    since: str | None = typer.Option(
        None, "--since", help="Start of the period, ISO 8601; default 30 days before --until"
    ),
    until: str | None = typer.Option(None, "--until", help="End of the period, ISO 8601; default now"),
    responder: str | None = typer.Option(None, "--responder", help="Only moves to or from this responder id"),
    move: list[str] | None = typer.Option(None, "--move", help="Only this move kind; repeat for several"),
    search: str | None = typer.Option(None, "--search", help="Only reports whose title holds every word, or #N"),
    limit: int = typer.Option(100, "--limit", help="Moves to show, at most 500"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show which reports went to which responder over a period, and how they moved."""
    params: dict = {"limit": limit, "move": move or []}
    for key, value in (
        ("since", since),
        ("until", until),
        ("responder", responder),
        ("q", search),
        ("cursor", cursor),
    ):
        if value:
            params[key] = value
    resp = api_get("/api/admin/issue-triage/history", params=params)
    if resp.status_code == 404:
        typer.echo("Issue triage is off on this instance: turn on the issue_triage switch.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"From {body['since']} to {body['until']}")
    if body["responders"]:
        typer.echo(
            f"{'Responder':<30} {'received':>9} {'passed on':>10} {'declined':>9} {'withdrawn':>10} {'resolved':>9}"
        )
    for r in body["responders"]:
        typer.echo(
            f"{fixed_width_cell(r['name'], 30)} {r['received']:>9} {r['passed_on']:>10} {r['declined']:>9} "
            f"{r['withdrawn']:>10} {r['resolved']:>9}"
        )
    total = body.get("total")
    typer.echo(f"Moves: {len(body['moves'])}" + (f" of {total}" if total is not None else "") + ", newest first")
    for m in body["moves"]:
        typer.echo(_move_line(m))
    if body.get("next_cursor"):
        typer.echo(f"More: --cursor {body['next_cursor']}")
