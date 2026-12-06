"""`agnes issue …` — report a problem and follow your own reports.

Subcommand → route (all accept the default `agnes auth login` credential):

    issue report TITLE      POST /api/issues (+ PUT /api/issues/{id}/screenshot)
    issue list               GET  /api/issues/mine
    issue show ID            GET  /api/issues/{id}
    issue comment ID TEXT    POST /api/issues/{id}/comments
    issue shared             GET  /api/issues/shared
    issue participants …     GET  /api/issues/{id}, POST /api/issues/{id}/participants,
                             DELETE /api/issues/{id}/participants/{who}

ID is `42`, `#42`, `iss_…`, or the support tracker's key (`TEAG-123`,
case-insensitive) — every subcommand accepts any of them, because one
resolver (`IssueReportsPgRepository.get`) serves every surface.
The admin queue is `agnes admin issue …` (placement follows authority — same
split as `semantic-model feedback` vs `admin semantic feedback`: this group
is any signed-in user's own reports, the admin group is every report).
"""

from __future__ import annotations

import json
import platform
from datetime import UTC, datetime
from pathlib import Path

import typer

from cli import issue_status_filter
from cli.api_paths import encode_segment
from cli.client import api_delete, api_get, api_post, api_put, error_detail_object
from cli.error_render import render_error
from cli.fixed_width import column_width, fixed_width_row
from cli.issue_render import comment_author as _comment_author
from cli.issue_render import header_line as _header_line
from cli.issue_render import reporter_name
from cli.query_hints import issue_not_found_hint

issue_app = typer.Typer(help="Report a problem and follow your own reports", no_args_is_help=True)

_CLIENT_HEADER = {"X-Agnes-Client": "cli"}
_ISSUES_PATH = "/api/issues"
_MINE_PATH = "/api/issues/mine"
_ASSIGNED_PATH = "/api/issues/assigned"
_SHARED_PATH = "/api/issues/shared"
#: Mirrors `_MAX_SCREENSHOT_BYTES` in app/api/issues.py — checked client-side
#: so an oversized file is refused before it is read, not after.
_MAX_SCREENSHOT_BYTES = 3 * 1024 * 1024


def _fail(resp) -> None:
    """Render an HTTP error response and exit non-zero.

    Two special cases before the generic ``render_error`` fallback: a `501`
    is the A3 PG-first-ratchet refusal (this table is Postgres-only), which
    reads better as one plain sentence than the raw typed body, and a `404`
    gets the shared "list your reports" hint prepended — issue ids must not
    be probeable, so the CLI never distinguishes "wrong id" from "someone
    else's report" (see `app/api/issues.py`'s `_owned_or_admin`).
    """
    if resp.status_code == 501:
        typer.echo(
            "This command needs the Postgres app-state backend — this instance still runs the frozen "
            "DuckDB backend. Migrate it (see docs/migrations.md) to use issue reporting.",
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
    """Normalize a ref into a safe URL path segment.

    The server resolves every form itself (`42`, `#42`, `iss_…`, a tracker
    key), so this only strips the leading `#` a caller may have typed and then
    percent-encodes what is left — the same treatment the MCP tools already
    give it (`app/api/mcp/foundation_tools.py::_issue_ref`). Encoding stopped
    mattering only in theory once tracker keys became resolvable: their
    alphabet is the tracker's, and an unencoded `?` or `#` in one re-shapes
    the request instead of naming a report. A key containing `/` is still not
    addressable by ref at all — no single path segment can carry it — and
    `agnes issue show <iss_ id>` is the way to reach such a report.
    """
    from urllib.parse import quote

    return quote(issue_id.strip().lstrip("#"), safe="")


def _display_ref(ref: str) -> str:
    return f"#{ref}" if ref.isdigit() else ref


def _doctor_client_section() -> dict:
    """The client half of `agnes doctor` (never the admin-only server half —
    that one calls out to the server and can carry another user's data)."""
    from cli.commands.doctor import attachable_client_section

    return attachable_client_section()


def _age(iso_ts: str | None) -> str:
    """Compact age like `3d` / `4h` / `12m`, or `-` when unparseable."""
    if not iso_ts:
        return "-"
    try:
        dt = datetime.fromisoformat(str(iso_ts))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
    except ValueError:
        return "-"
    delta = datetime.now(UTC) - dt
    seconds = max(delta.total_seconds(), 0)
    if seconds >= 86400:
        return f"{int(seconds // 86400)}d"
    if seconds >= 3600:
        return f"{int(seconds // 3600)}h"
    return f"{int(seconds // 60)}m"


def _replies_label(count: int) -> str:
    if not count:
        return "-"
    return f"{count} reply" if count == 1 else f"{count} replies"


@issue_app.command("report")
def report(
    title: str = typer.Argument(..., help="One line: what is wrong"),
    body: str | None = typer.Option(None, "-m", "--body", help="What happened"),
    url: str | None = typer.Option(
        None, "--url", help="URL of the page the problem is on (http/https, or a path on this instance)"
    ),
    screenshot: Path | None = typer.Option(None, "--screenshot", exists=True, dir_okay=False, help="PNG to attach"),
    attach_doctor: bool = typer.Option(
        False, "--attach-doctor", help="Embed the client section of `agnes doctor` (auth/workspace/local-delivery)"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Report a problem — a bug, a wrong answer, something missing, or something unclear.

    Any signed-in caller. Stored in this instance; a text summary is
    mirrored to the operator's channel when one is configured (see
    `docs/issue-reporting.md`). The client version, platform, and a
    timestamp are attached automatically — `--attach-doctor` additionally
    embeds the client half of a support bundle.
    """
    # Validate the screenshot BEFORE the report is created. Checking it at the
    # upload site meant an oversized file still filed the report, told the
    # server to expect a screenshot — so the operator mirror waited 20 s for an
    # upload that never came — and then exited without printing the number, so
    # the reporter believed nothing had been filed and reported it again
    # (#2402). Refusing up front costs nothing and leaves no orphan.
    if screenshot is not None:
        size = screenshot.stat().st_size
        if size > _MAX_SCREENSHOT_BYTES:
            typer.echo(
                f"{screenshot.name} is {size / 1024 / 1024:.1f} MB — the limit is 3 MB. "
                "Attach a smaller image, or report it without one. Nothing was filed.",
                err=True,
            )
            raise typer.Exit(2)

    from cli.main import _cli_version

    context: dict = {
        "cli_version": _cli_version(),
        "platform": platform.platform(),
        "captured_at": datetime.now(UTC).isoformat(),
    }
    if attach_doctor:
        context["doctor"] = _doctor_client_section()

    resp = api_post(
        _ISSUES_PATH,
        json={
            "title": title,
            "body": body,
            "page_url": url,
            "context": context,
            # The upload is a separate PUT below, so the operator mirror has
            # to be told to wait for it — otherwise its message names no
            # screenshot even when `--screenshot` attached one.
            "expect_screenshot": screenshot is not None,
        },
        headers=_CLIENT_HEADER,
    )
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()

    if screenshot is not None:
        data = screenshot.read_bytes()
        put = api_put(
            f"{_ISSUES_PATH}/{row['id']}/screenshot",
            content=data,
            headers={"Content-Type": "image/png", **_CLIENT_HEADER},
        )
        if put.status_code != 204:
            typer.echo(f"Filed #{row['number']} but the screenshot was refused: {put.text}", err=True)

    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"Filed #{row['number']} ({row['id']})")
    # Deliberately says nothing about webhook delivery. The creation response
    # ALWAYS predates it — the operator mirror is a background task that has
    # not run yet, and with a screenshot it waits on purpose — so reading
    # `webhook_delivered_at` here reported "no operator channel confirmed
    # delivery" even when the message landed a second later (review on
    # #2402). What is true at this point is that the report is stored; whether
    # the chat copy went out is `agnes issue show` a moment later.
    typer.echo(f"Follow it: agnes issue show {row['number']}")


@issue_app.command("list")
def list_issues(
    status: str = typer.Option(issue_status_filter.DEFAULT, "--status", help=issue_status_filter.HELP),
    limit: int = typer.Option(50, "--limit", min=1, help="Max rows to show"),
    search: str | None = typer.Option(
        None, "--search", help="Only reports whose title or message holds every word, or #N"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Your own issue reports, most recently active first."""
    resp = issue_status_filter.get(api_get, _MINE_PATH, status, limit, search)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return

    rows = body.get("data", [])
    if not rows:
        typer.echo(
            "No reports match the search."
            if search
            else 'No issues yet. Report one with: agnes issue report "<what is wrong>"'
        )
        return

    # TICKET and CATEGORY are both blank until the support tracker has the
    # report: `external_key` lands when the outbound send does, the category
    # when triage classifies it. The KIND column these replaced was a
    # reporter's own guess, and since no client sends one any more it would
    # read `bug` on every row for ever.
    number_width = column_width(5, (r.get("number") for r in rows)) + 1
    reply_labels = [_replies_label(r.get("comment_count", 0)) for r in rows]
    widths = (number_width, 11, 17, 9, column_width(9, reply_labels), 5)
    typer.echo(fixed_width_row(widths, "#", "TICKET", "CATEGORY", "STATUS", "REPLIES", "AGE", "TITLE"))
    for r, replies in zip(rows, reply_labels, strict=True):
        typer.echo(
            fixed_width_row(
                widths,
                f"#{r.get('number')}",
                r.get("external_key"),
                r.get("external_category"),
                r.get("status"),
                replies,
                _age(r.get("created_at")),
                r.get("title"),
            )
        )
    truncated = body.get("truncated")
    if truncated:
        typer.echo(
            f"… showing {truncated['limit']} of {truncated['total']}: --limit reads at most 500, "
            "narrow the rest with --search or --status"
        )


@issue_app.command("show")
def show_issue(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """One issue report — header, body, then comments."""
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
    people = (row.get("participants") or {}).get("people") or []
    if people:
        typer.echo("")
        typer.echo("Participants: " + ", ".join(p.get("email") or p.get("user_id") for p in people))
    comments = row.get("comments") or []
    typer.echo("")
    typer.echo(f"--- {len(comments)} comment{'' if len(comments) == 1 else 's'}")
    for c in comments:
        typer.echo(f"[{c.get('author_team') or c.get('author_kind')}] {_comment_author(c)} {c.get('created_at')}")
        typer.echo(f"  {c.get('body')}")


@issue_app.command("comment")
def add_comment(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    text: str = typer.Argument(..., metavar="TEXT", help="Comment text"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Add a comment to one of your own issue reports."""
    ref = _ref(issue_id)
    resp = api_post(f"{_ISSUES_PATH}/{ref}/comments", json={"body": text}, headers=_CLIENT_HEADER)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Comment added to {_display_ref(ref)}")


@issue_app.command("escalate")
def escalate(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Ask for a person on a report held for an automated answer."""
    resp = api_post(f"{_ISSUES_PATH}/{_ref(issue_id)}/escalate", headers=_CLIENT_HEADER)
    detail = error_detail_object(resp) if resp.status_code == 404 else None
    if isinstance(detail, dict) and detail.get("error") == "not_found":
        typer.echo(detail.get("message", "Not available on this instance."), err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Sent #{body['report'].get('number')} to a person")


@issue_app.command("assigned")
def list_assigned(
    status: str = typer.Option(issue_status_filter.DEFAULT, "--status", help=issue_status_filter.HELP),
    limit: int = typer.Option(100, "--limit", min=1, help="Max rows to show"),
    search: str | None = typer.Option(
        None, "--search", help="Only reports whose title, message or reporter holds every word, or #N"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Issue reports assigned to your teams, most recently active first."""
    _list_queue(_ASSIGNED_PATH, status, limit, as_json, "Nothing is assigned to your teams.", search)


def _list_queue(path: str, status: str, limit: int, as_json: bool, empty: str, search: str | None = None) -> None:
    resp = issue_status_filter.get(api_get, path, status, limit, search)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data", [])
    if not rows:
        typer.echo("No reports match the search." if search else empty)
        return
    teamed = any(r.get("responder") for r in rows)
    number_width = column_width(5, (r.get("number") for r in rows)) + 1
    widths = (number_width, 9, *((17,) if teamed else ()), 28, 5)
    team_header = ("TEAM",) if teamed else ()
    typer.echo(fixed_width_row(widths, "#", "STATUS", *team_header, "REPORTER", "AGE", "TITLE"))
    for r in rows:
        team = ((r.get("responder") or {}).get("name"),) if teamed else ()
        typer.echo(
            fixed_width_row(
                widths,
                f"#{r.get('number')}",
                r.get("status"),
                *team,
                reporter_name(r),
                _age(r.get("created_at")),
                r.get("title"),
            )
        )
    truncated = body.get("truncated")
    if truncated:
        typer.echo(
            f"… showing {truncated['limit']} of {truncated['total']}: --limit reads at most 500, "
            "narrow the rest with --search or --status"
        )


@issue_app.command("resolve")
def resolve_assigned(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    version: int = typer.Option(..., "--version", help="The report's triage version, from: agnes issue show --json"),
    note: str | None = typer.Option(None, "--note", help="What was done about it, shown to the reporter"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Resolve an issue report assigned to a responder group you are in."""
    resp = api_post(f"{_ISSUES_PATH}/{_ref(issue_id)}/resolve", json={"resolution_note": note, "version": version})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"Resolved: #{row.get('number')} by {row.get('resolved_by')}")


@issue_app.command("await-reporter")
def await_reporter_assigned(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    version: int = typer.Option(..., "--version", help="The report's triage version, from: agnes issue show --json"),
    undo: bool = typer.Option(False, "--undo", help="Stop waiting and reopen it"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Mark a report assigned to you as waiting on its reporter, or reopen it."""
    resp = api_post(
        f"{_ISSUES_PATH}/{_ref(issue_id)}/awaiting-reporter", json={"waiting": not undo, "version": version}
    )
    if resp.status_code == 404:
        detail = error_detail_object(resp)
        if isinstance(detail, dict) and detail.get("error") == "not_found":
            typer.echo(detail.get("message", "Not available on this instance."), err=True)
            raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"#{row.get('number')}: {'open' if undo else 'waiting on the reporter'}")


@issue_app.command("reassign")
def reassign(
    issue_id: str = typer.Argument(..., help="Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"),
    to: str = typer.Option(..., "--to", help="Responder id from the rubric; default for the coordinators"),
    reason: str = typer.Option(..., "--reason", help="Why it moves. Only staff see it"),
    version: int = typer.Option(..., "--version", help="The report's triage version, from: agnes issue show --json"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Move an issue report to another responder, with a reason.

    Moving a report the support tracker holds to a group or the coordinators withdraws it from support: the
    ticket is closed as withdrawn and nothing more is sent to it. Moving a report support declined, or one
    withdrawn, back to the support tracker sends it there again: support reopens its ticket, or opens a new one.
    """
    resp = api_post(f"{_ISSUES_PATH}/{_ref(issue_id)}/reassign", json={"to": to, "reason": reason, "version": version})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Moved #{body['number']} to {body['responder']['name']}")
    if body.get("withdrawn_key"):
        typer.echo(f"Withdrawn from support: {body['withdrawn_key']} is closed as withdrawn")
    if body.get("relinked_key"):
        typer.echo(f"Sent to support again: support reopens {body['relinked_key']}, or opens a new ticket")


@issue_app.command("duplicate")
def mark_duplicate(
    issue_id: str = typer.Argument(..., help="The duplicate: id (iss_…), number (42) or #number"),
    of: str = typer.Option(..., "--of", help="The original report: id, number or #number"),
    reason: str = typer.Option(..., "--reason", help="Why it is a duplicate. Only staff see it"),
    version: int = typer.Option(..., "--version", help="The duplicate's triage version, from: agnes issue show --json"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Mark an issue report a duplicate of another report.

    The duplicate is resolved and its reporter and participants join the original. A duplicate the support
    tracker holds is withdrawn from it: the ticket is closed as withdrawn.
    """
    resp = api_post(f"{_ISSUES_PATH}/{_ref(issue_id)}/duplicate", json={"of": of, "reason": reason, "version": version})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Marked #{body['number']} a duplicate of #{body['duplicate_of']['number']}")
    typer.echo(f"Joined #{body['duplicate_of']['number']}: {len(body['added'])}")
    for person in body["left_out"]:
        why = "the report is full" if person["reason"] == "limit" else "cannot see it"
        typer.echo(f"Left out: {person.get('email') or person['user_id']} ({why})")
    if body.get("withdrawn_key"):
        typer.echo(f"Withdrawn from support: {body['withdrawn_key']} is closed as withdrawn")


@issue_app.command("shared")
def list_shared(
    status: str = typer.Option(issue_status_filter.DEFAULT, "--status", help=issue_status_filter.HELP),
    limit: int = typer.Option(50, "--limit", min=1, help="Max rows to show"),
    search: str | None = typer.Option(
        None, "--search", help="Only reports whose title, message or reporter email holds every word, or #N"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Issue reports you take part in as a participant, most recently active first."""
    _list_queue(_SHARED_PATH, status, limit, as_json, "Nobody has added you to a report yet.", search)


participants_app = typer.Typer(help="Participants in an issue report besides the reporter.", no_args_is_help=True)
issue_app.add_typer(participants_app, name="participants")

_ISSUE_ARG_HELP = "Issue id (iss_…), number (42), #number, or tracker key (TEAG-123)"


@participants_app.command("list")
def list_participants(
    issue_id: str = typer.Argument(..., help=_ISSUE_ARG_HELP),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Who takes part in a report, and who added them."""
    resp = api_get(f"{_ISSUES_PATH}/{_ref(issue_id)}")
    if resp.status_code != 200:
        _fail(resp)
    block = resp.json().get("participants")
    if as_json:
        typer.echo(json.dumps(block, indent=2, default=str))
        return
    if block is None:
        typer.echo("Participants are not available on this server.")
        return
    people = block.get("people") or []
    if not people:
        typer.echo("Nobody besides the reporter takes part in this report.")
        return
    for p in people:
        who = p.get("email") or p.get("user_id")
        by = p.get("added_by_email") or p.get("added_by") or "—"
        typer.echo(f"{who}{' (you)' if p.get('you') else ''}  added by {by} {_age(p.get('added_at'))} ago")
    typer.echo(f"{len(people)} of {block.get('max')}")


@participants_app.command("add")
def add_participant(
    issue_id: str = typer.Argument(..., help=_ISSUE_ARG_HELP),
    email: str = typer.Argument(..., help="Email of a user of this instance"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Add someone to a report. They see it and get its notifications."""
    ref = _ref(issue_id)
    resp = api_post(f"{_ISSUES_PATH}/{ref}/participants", json={"email": email})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if body.get("added"):
        typer.echo(f"Added {email} to {_display_ref(ref)}")
    else:
        typer.echo(f"{email} already takes part in {_display_ref(ref)}")


def _remove(issue_id: str, who: str) -> str:
    ref = _ref(issue_id)
    resp = api_delete(f"{_ISSUES_PATH}/{ref}/participants/{encode_segment(who)}")
    if resp.status_code != 204:
        _fail(resp)
    return _display_ref(ref)


@participants_app.command("remove")
def remove_participant(
    issue_id: str = typer.Argument(..., help=_ISSUE_ARG_HELP),
    who: str = typer.Argument(..., help="The participant's email or user id"),
):
    """Take someone off a report (the reporter, its responders and admins)."""
    typer.echo(f"Removed {who} from {_remove(issue_id, who)}")


@participants_app.command("leave")
def leave(issue_id: str = typer.Argument(..., help=_ISSUE_ARG_HELP)):
    """Stop taking part in a report someone added you to."""
    typer.echo(f"You left {_remove(issue_id, 'me')}")
