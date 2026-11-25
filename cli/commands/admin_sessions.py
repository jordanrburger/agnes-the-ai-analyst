"""`agnes admin sessions` — terminal access to the global Sessions browser.

Three subcommands mirroring the new /api/admin/sessions/* endpoints:

    agnes admin sessions list                       # all sessions, table view
    agnes admin sessions list --errors --since 7d   # only sessions with tool errors
    agnes admin sessions show <user> <file>         # transcript dump (chronological)
    agnes admin sessions download <user> <file>     # save the raw .jsonl

`<user>` is the e-mail the listing prints in its User column (the server
resolves it to the on-disk session directory) or that directory name itself.

All need transcript access (the admin role while super admin mode is off); `annotate` also needs admin.
"""

from __future__ import annotations

import json as json_lib
from pathlib import Path
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_put
from cli.commands.admin_activity import _handle_error, _parse_since

sessions_app = typer.Typer(help="Browse Claude Code sessions across all users (needs transcript access)")


#: `{username}` / `{session_file}` are URL path SEGMENTS — percent-encode
#: them so an e-mail (`@`, `+`) or any other unexpected character reaches the
#: server as one segment instead of silently re-shaping the request path.
def _seg(value: str) -> str:
    return quote(value, safe="")


def _fmt_duration(s: int | None) -> str:
    if s is None:
        return "—"
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    return f"{s / 3600:.1f}h"


def _fmt_tokens(n: int | None) -> str:
    if n is None:
        return "—"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def _fmt_cost(v: float | None) -> str:
    """A dash, never ``$0.00``, when the server sent ``None`` — that means no
    usage was recorded for the session, which is not a measurement of zero
    spend (see ``_tokens_and_cost`` in app/api/admin_sessions.py)."""
    if v is None:
        return "—"
    if v == 0:
        return "$0"
    if v < 0.01:
        return f"${v:.4f}"
    if v < 100:
        return f"${v:.2f}"
    return f"${v:,.0f}"


def _fmt_outcome(o: dict | None) -> str:
    """The session-analysis verdict, or a dash when nobody analyzed it —
    which is a third state, not a quiet success."""
    if not o:
        return "—"
    if o.get("succeeded"):
        return "ok"
    return f"FAILED {o['failure_type']}"[:22] if o.get("failure_type") else "FAILED"


def _fmt_ts(iso: str | None) -> str:
    if not iso:
        return "—"
    # Compact for table display: YYYY-MM-DD HH:MM
    return iso.replace("T", " ")[:16]


@sessions_app.command("list")
def list_sessions(
    since: str = typer.Option(
        "7d",
        "--since",
        help="How far back to look (e.g. 1h, 24h, 7d, 30d, or raw minutes)",
    ),
    anchor: str = typer.Option(
        "uploaded",
        "--anchor",
        help="Window anchor: 'uploaded' (arrival — default) or 'started'",
    ),
    user: str | None = typer.Option(
        None,
        "--user",
        "-u",
        help="Filter to a single user — the e-mail shown in the User column (exact match)",
    ),
    errors_only: bool = typer.Option(
        False,
        "--errors",
        help="Show only sessions where at least one tool call failed",
    ),
    model: str | None = typer.Option(
        None,
        "--model",
        help="Filter by primary model name (e.g. 'claude-sonnet-5-5')",
    ),
    source: str | None = typer.Option(
        None,
        "--source",
        help="Where the session came from: 'chat' (exported web chat), 'cli' (every coding-agent session), 'upload' (an uploaded transcript) or 'telemetry' (received over OpenTelemetry). All by default.",
    ),
    outcome: str | None = typer.Option(
        None,
        "--outcome",
        help="Session-analysis verdict: 'succeeded', 'failed', or 'unknown' for conversations "
        "nobody has analyzed. Needs the Postgres app-state backend.",
    ),
    category: str | None = typer.Option(
        None,
        "--category",
        help="Conversation Category, by id or name; '__unplaced__' for analysed conversations with none. "
        "Needs Postgres.",
    ),
    q: str | None = typer.Option(
        None,
        "--q",
        "--query",
        "-q",
        help="Search session_id or filename",
    ),
    tag: str | None = typer.Option(
        None, "--tag", help="Only sessions a reviewer tagged with this tag. Needs Postgres."
    ),
    review: str | None = typer.Option(
        None,
        "--review",
        help="Review queue: 'needs_review' (the extraction flagged it, or somebody asked), "
        "'reviewed', or 'unreviewed' (nobody has looked). Needs Postgres.",
    ),
    rating: str | None = typer.Option(None, "--rating", help="A reviewer's own call: 'good' or 'bad'. Needs Postgres."),
    identity: str | None = typer.Option(
        None,
        "--identity",
        help="Only telemetry sessions of this client identity, an id that agnes admin telemetry identities "
        "lists. Needs Postgres.",
    ),
    limit: int = typer.Option(50, "--limit", help="Rows per page (1–200)"),
    offset: int = typer.Option(0, "--offset", help="Rows to skip (up to 50000)"),
    cursor: str | None = typer.Option(
        None,
        "--cursor",
        help="Resume after a previous page: the cursor its 'Next page' line printed, with the same options; replaces --offset",
    ),
    sort: str = typer.Option(
        "tool_errors:desc",
        "--sort",
        help=(
            "Sort spec: `<col>:<asc|desc>`. Cols: started_at, tool_calls, tool_errors, "
            "active_seconds, username, primary_model, total_tokens (cost has no sort of "
            "its own — it is derived from tokens and the model)"
        ),
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """List sessions across all users.

    Default sort surfaces error-heavy sessions first so operators can drill
    into failures quickly. Pass `--sort started_at:desc` for chronological.
    """
    params = {
        "since_minutes": _parse_since(since),
        "anchor": anchor,
        "limit": limit,
        "sort": sort,
    }
    if cursor:
        params["cursor"] = cursor
    else:
        params["offset"] = offset
    if user:
        params["username"] = user
    if model:
        params["model"] = model
    if source:
        params["source"] = source
    if outcome:
        params["outcome"] = outcome
    if category:
        params["category"] = category
    if errors_only:
        params["only_errors"] = "true"
    if q:
        params["q"] = q
    if tag:
        params["tag"] = tag
    if review:
        params["review"] = review
    if rating:
        params["rating"] = rating
    if identity:
        params["identity_id"] = identity

    resp = api_get("/api/admin/sessions/list", params=params)
    _handle_error(resp, "sessions list")
    data = resp.json()

    if as_json:
        typer.echo(json_lib.dumps(data, indent=2, default=str))
        return

    rows = data.get("rows", [])
    if not rows:
        typer.echo("No sessions match these filters.")
        return

    # Compact table layout — fits a 120-char terminal.
    outcomes_on = bool((data.get("outcomes") or {}).get("available"))
    header = (
        f"{'When':<17} {'User':<20} {'Source':<10} {'Active':>7} {'Tools':>6} {'Errs':>5} "
        + (f"{'Outcome':<22} " if outcomes_on else "")
        + f"{'Tokens':>8} {'Cost':>9} {'Model':<28} {'File':<24}"
    )
    typer.echo(header)
    typer.echo("-" * len(header))
    for r in rows:
        when = _fmt_ts(r.get("started_at"))
        uname = (r.get("username") or ("(unassigned)" if r.get("identity") == "unassigned" else "—"))[:20]
        source_s = (r.get("source") or "—")[:10]
        active = _fmt_duration(r.get("active_seconds"))
        # ALL call kinds, from the server's own derived figure: which
        # columns add up to that depends on the row's processor version
        # (see `_CALLS_SUM`), so adding them here counted every MCP and
        # subagent call twice on any row written since v10.
        total = r.get("tool_calls_total")
        tools = str(total if total is not None else (r.get("tool_calls") or 0))
        errs = str(r.get("tool_errors") or 0)
        model_s = (r.get("primary_model") or "—")[:28]
        fname = (r.get("session_file") or "").split("/")[-1][:24]
        # Highlight error rows with a leading `!`
        prefix = "! " if (r.get("tool_errors") or 0) > 0 else "  "
        tokens = _fmt_tokens(r.get("total_tokens"))
        # `priced_as` is None exactly when the price table did not recognize
        # the session's model and the guardrail default priced it: an upper
        # bound, marked `~` rather than printed as a measurement.
        cost = _fmt_cost(r.get("cost_usd"))
        if r.get("cost_usd") is not None and r.get("priced_as") is None:
            cost = "~" + cost
        typer.echo(
            f"{prefix}{when:<15} {uname:<20} {source_s:<10} {active:>7} {tools:>6} {errs:>5} "
            + (f"{_fmt_outcome(r.get('outcome')):<22} " if outcomes_on else "")
            + f"{tokens:>8} {cost:>9} {model_s:<28} {fname:<24}"
        )

    typer.echo("")
    total = data.get("total", 0)
    shown = f"Showing {len(rows)} of {total}." if cursor else f"Showing {offset + 1}-{offset + len(rows)} of {total}."
    next_cursor = data.get("next_cursor")
    typer.echo(
        shown
        + (f"  Next page: the same options, with --cursor {next_cursor} in place of --offset" if next_cursor else "")
    )


@sessions_app.command("annotate")
def annotate(
    user: str = typer.Argument(..., help="The e-mail in the User column, or the on-disk session directory"),
    session_file: str = typer.Argument(..., help="The session's filename, e.g. 8b1d-claude.jsonl"),
    tag: list[str] = typer.Option(
        None, "--tag", help="Set the tags (repeatable). Passing none leaves existing tags alone; --tag '' clears them."
    ),
    note: str | None = typer.Option(None, "--note", help="Free-text note. Pass '' to clear it."),
    review: str | None = typer.Option(
        None, "--review", help="'needs_review', 'reviewed', or '' to say nothing either way."
    ),
    rating: str | None = typer.Option(None, "--rating", help="Your own call: 'good', 'bad', or '' for none."),
    remove: bool = typer.Option(False, "--remove", help="Delete the annotation entirely."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Record what a human thinks of one session.

    Partial by design: what you do not pass is left as it is, so adding a
    rating never drops somebody else's tags. An empty string CLEARS a field
    — that is a different instruction from leaving it out.

    Needs the Postgres app-state backend (`session_annotations` is PG-only);
    on a DuckDB instance this refuses with a typed 501 rather than
    pretending to have stored something.
    """
    path = f"/api/admin/sessions/{_seg(user)}/{_seg(session_file)}/annotation"

    if remove:
        resp = api_delete(path)
        _handle_error(resp, "session annotation")
        # 204, no body: "already gone" and "just removed" are the same success.
        # `--json` still has to emit JSON — a caller that asked for a parseable
        # answer gets one on every path, or the flag is a promise the command
        # keeps only sometimes.
        if as_json:
            typer.echo(json_lib.dumps({"removed": True, "session_file": session_file}, indent=2))
            return
        typer.echo("Annotation removed.")
        return

    body: dict = {}
    if tag:
        # `--tag ''` is the clear; anything else is the new set.
        body["tags"] = [t for t in tag if t]
    if note is not None:
        body["note"] = note or None
    if review is not None:
        body["review_state"] = review or None
    if rating is not None:
        body["rating"] = rating or None
    if not body:
        typer.echo("Nothing to set. Pass --tag, --note, --review, --rating, or --remove.", err=True)
        raise typer.Exit(2)

    resp = api_put(path, json=body)
    _handle_error(resp, "session annotation")
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2, default=str))
        return
    typer.echo(f"{data.get('session_file')}")
    typer.echo(f"  tags    {', '.join(data.get('tags') or []) or '—'}")
    typer.echo(f"  review  {data.get('review_state') or '—'}")
    typer.echo(f"  rating  {data.get('rating') or '—'}")
    if data.get("note"):
        typer.echo(f"  note    {data['note']}")
    # Who and when, always: an annotation nobody owns is a rumour.
    typer.echo(f"  by      {data.get('updated_by_email') or '—'} at {data.get('updated_at') or '—'}")


@sessions_app.command("search")
def search_sessions(
    term: str = typer.Argument(..., help="Text to look for in the transcripts, summaries and ids"),
    since: str = typer.Option("7d", "--since", help="How far back to look (e.g. 1h, 24h, 7d, 30d)"),
    anchor: str = typer.Option("uploaded", "--anchor", help="Window anchor: 'uploaded' (default) or 'started'"),
    user: str | None = typer.Option(None, "--user", "-u", help="Filter to a single user (exact e-mail)"),
    model: str | None = typer.Option(None, "--model", help="Filter by primary model name"),
    source: str | None = typer.Option(None, "--source", help="'chat', 'cli', 'upload' or 'telemetry'"),
    outcome: str | None = typer.Option(
        None,
        "--outcome",
        help="Session-analysis verdict: 'succeeded', 'failed' or 'unknown'. Needs Postgres.",
    ),
    category: str | None = typer.Option(
        None, "--category", help="Conversation Category, by id or name; '__unplaced__' for analysed conversations with none. "
        "Needs Postgres."
    ),
    errors_only: bool = typer.Option(False, "--errors", help="Only sessions where a tool call failed"),
    tag: str | None = typer.Option(None, "--tag", help="Only sessions carrying this reviewer tag. Needs Postgres."),
    review: str | None = typer.Option(
        None, "--review", help="'needs_review', 'reviewed' or 'unreviewed'. Needs Postgres."
    ),
    rating: str | None = typer.Option(None, "--rating", help="A reviewer's own call: 'good' or 'bad'. Needs Postgres."),
    limit: int = typer.Option(50, "--limit", help="Rows to print (1–200)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Find sessions by what they were ABOUT.

    `list --q` matches session ids and filenames. This reads the transcripts
    too — on demand, never indexed — for the sessions the other filters
    select, plus the analysis pipeline's own task summaries where they exist.

    The read budget is finite, and the coverage line says what it did NOT
    read: a window too large to search looks exactly like a window with
    nothing in it otherwise.

    Scope: server, always, and there is no second one to choose between.
    Every other user's transcripts exist only where they were collected, so
    a `--scope local` would be an empty answer dressed as a search and a
    `--scope auto` would be this. The command-UX standard's scope model
    governs commands that must decide BETWEEN places to look (`agnes query`,
    `agnes search`); what it asks of a single-scope command is that the
    output say where it looked and never narrow silently — the `\\[scope]`
    note below and the coverage line do exactly that.
    """
    params: dict = {
        "q": term,
        "since_minutes": _parse_since(since),
        "anchor": anchor,
        "limit": limit,
    }
    for key, value in (
        ("username", user),
        ("model", model),
        ("source", source),
        ("outcome", outcome),
        ("category", category),
        # The same filters the listing takes: a search is a narrowing of the
        # same window, and a filter that exists on one and not the other
        # sends the operator back to the page to do half the job.
        ("tag", tag),
        ("review", review),
        ("rating", rating),
    ):
        if value:
            params[key] = value
    if errors_only:
        params["only_errors"] = "true"

    # Origin, stated rather than assumed — same `[scope]` convention as
    # `agnes query`'s auto-fallback note.
    from cli.query_hints import scope_line

    typer.echo(scope_line("server — cross-user transcripts live only where they were collected"), err=True)

    resp = api_get("/api/admin/sessions/search", params=params)
    _handle_error(resp, "sessions search")
    data = resp.json()

    if as_json:
        typer.echo(json_lib.dumps(data, indent=2, default=str))
        return

    info = data.get("search") or {}
    rows = data.get("rows", [])
    if not rows:
        # `!r` rather than hand-quoting: the repo's SQL-identifier guard reads
        # a quoted `{…}` in a literal as a hand-escaped identifier, and it is
        # right to — this is the one place in the file where it isn't one.
        typer.echo(f"No session in this window mentions {term!r}.")
        typer.echo(_coverage_line(info))
        typer.echo("Widen the window with --since, or drop a filter, to search more sessions.")
        return

    header = f"{'When':<17} {'User':<20} {'Match':<11} {'File':<24} Evidence"
    typer.echo(header)
    typer.echo("-" * min(len(header) + 40, 120))
    for r in rows:
        when = _fmt_ts(r.get("started_at"))
        uname = (r.get("username") or "—")[:20]
        # WHERE it matched travels with the row: a hit in a filename and a
        # hit in what someone actually asked are not the same evidence.
        kind = {"name": "id", "summary": "summary", "transcript": "transcript"}.get(r.get("match"), "—")
        fname = (r.get("session_file") or "").split("/")[-1][:24]
        snippet = (r.get("snippet") or "").replace("\n", " ")[:60]
        typer.echo(f"{when:<17} {uname:<20} {kind:<11} {fname:<24} {snippet}")

    typer.echo("")
    matched = info.get("matched", len(rows))
    # One page, no cursor: matches are recomputed per request, so an offset
    # would re-read the same transcripts only to skip them.
    more = f" Only the first {len(rows)} are listed — narrow --since or a filter." if matched > len(rows) else ""
    typer.echo(f"{matched} match(es). {_coverage_line(info)}{more}")


def _coverage_line(info: dict) -> str:
    """What the search read, and what it did not.

    Printed on every search, hit or miss, because the honest answer to "is it
    in there?" depends on how much of "there" was actually read.
    """
    candidates = info.get("candidates", 0)
    if info.get("complete"):
        return f"Searched every session in this window ({candidates})."
    parts = []
    if info.get("unsearched"):
        names = {
            "candidate_cap": "too many sessions in this window",
            "file_cap": "the per-search file budget ran out",
            "byte_cap": "the per-search read budget ran out",
            "deadline": "the search ran out of time",
        }
        # Every cap that fired: two can bite in one request, and naming one
        # sends the reader to narrow the wrong thing.
        reasons = [names.get(r, r) for r in (info.get("stopped") or [])]
        why = " and ".join(reasons) if reasons else "the search stopped early"
        parts.append(f"{info['unsearched']} of {candidates} session(s) NOT searched — {why}")
    if info.get("unreadable"):
        parts.append(f"{info['unreadable']} transcript(s) could not be read")
    parts.append(f"{info.get('scanned', 0)} transcript(s) read")
    return "Partial: " + "; ".join(parts) + "."


def _handle_transcript_error(resp) -> None:
    """``_handle_error`` plus one refinement: a chat-session transcript's
    failure carries a structured ``{"error", "hint"}`` body (freshness
    follow-up, ``app/api/admin_sessions.py::transcript``) distinguishing
    "not exported yet" from "no such session" from "the session store did
    not answer" — surface the ``hint`` verbatim instead of the raw dict
    repr `_handle_error` would otherwise print.

    Both statuses that body can arrive on are handled: 404 for a session
    that genuinely has no transcript, and 503 for a lookup that failed and
    is worth retrying. Formatting only the 404 left the retryable case —
    the one where the operator most needs to be told to come back — as the
    only one printing a raw Python dict.
    """
    if resp.status_code in (404, 503):
        try:
            detail = resp.json().get("detail")
        except Exception:  # noqa: BLE001 — an unparseable body just means "no structured hint"
            detail = None
        if isinstance(detail, dict) and detail.get("hint"):
            fallback = "session_lookup_failed" if resp.status_code == 503 else "not_found"
            typer.echo(f"[err] {detail.get('error', fallback)}: {detail['hint']}", err=True)
            raise typer.Exit(1)
    _handle_error(resp, "sessions show")


@sessions_app.command("show")
def show_transcript(
    username: str = typer.Argument(
        ...,
        help="User e-mail as printed by `agnes admin sessions list`, or the on-disk session directory",
    ),
    session_file: str = typer.Argument(..., help="Session filename, e.g. abc-123-def.jsonl"),
    errors_only: bool = typer.Option(False, "--errors", help="Print only tool-result events flagged as errors"),
    as_json: bool = typer.Option(False, "--json", help="Raw JSON instead of pretty transcript"),
):
    """Print a session's transcript chronologically.

    Tool calls are shown with their JSON input; tool results show the
    flattened text output. Errored tool results are marked with [ERROR].
    Use `--errors` to grep to just the failures.
    """
    resp = api_get(f"/api/admin/sessions/{_seg(username)}/{_seg(session_file)}/transcript")
    _handle_transcript_error(resp)
    data = resp.json()

    if as_json:
        typer.echo(json_lib.dumps(data, indent=2, default=str))
        return

    summary = data.get("summary") or {}
    if summary:
        typer.echo(f"# Session: {username}/{session_file}")
        typer.echo(f"# Started:  {summary.get('started_at') or '—'}")
        typer.echo(f"# Active:   {_fmt_duration(summary.get('active_seconds'))}")
        native = summary.get("tool_calls") or 0
        mcp = summary.get("mcp_calls") or 0
        subagents = summary.get("subagent_dispatches") or 0
        total_calls = native + mcp + subagents
        typer.echo(
            f"# Tools:    {total_calls} calls ({native} native · {mcp} MCP · {subagents} subagent), "
            f"{summary.get('tool_errors') or 0} errors"
        )
        typer.echo(f"# Model:    {summary.get('primary_model') or '—'}")
        if data.get("identity_id"):
            typer.echo(f"# Identity: {data['identity_id']} ({data.get('identity_kind') or '—'})")
        typer.echo("")
    else:
        typer.echo(f"# Session: {username}/{session_file}  (no summary row — UsageProcessor hasn't run)")
        typer.echo("")

    events = data.get("events", [])
    if errors_only:
        events = [e for e in events if e.get("kind") == "tool_result" and e.get("is_error")]
        if not events:
            typer.echo("No tool errors in this session.")
            return

    for ev in events:
        kind = ev.get("kind")
        ts = (ev.get("ts") or "")[11:19]
        if kind == "text":
            role = ev.get("role", "user")
            typer.echo(f"--- [{ts}] {role.upper()} ---")
            typer.echo(ev.get("text") or "")
            typer.echo("")
        elif kind == "tool_use":
            tool = ev.get("tool_name") or "?"
            typer.echo(f"--- [{ts}] TOOL_USE: {tool} ---")
            inp = ev.get("input")
            typer.echo(json_lib.dumps(inp, indent=2) if inp is not None else "—")
            typer.echo("")
        elif kind == "tool_result":
            marker = "TOOL_RESULT [ERROR]" if ev.get("is_error") else "TOOL_RESULT"
            tu_id = ev.get("tool_use_id") or ""
            typer.echo(f"--- [{ts}] {marker} (for {tu_id[:8]}…) ---")
            typer.echo(ev.get("text") or "—")
            typer.echo("")


@sessions_app.command("download")
def download(
    username: str = typer.Argument(
        ...,
        help="User e-mail as printed by `agnes admin sessions list`, or the on-disk session directory",
    ),
    session_file: str = typer.Argument(..., help="Session filename, e.g. abc-123-def.jsonl"),
    output: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Where to write the file. Defaults to ./<session_file> in the current dir.",
    ),
):
    """Download the raw JSONL of a session.

    Useful when you want to feed it to another tool, grep with jq, or
    archive the conversation. Same audit-log entry as the web download.
    """
    # No stream=True: httpx.Client.get has no such kwarg (passing it raised
    # TypeError before the request ever left), and api_get buffers the
    # response body regardless. Session JSONLs are small; buffering is fine.
    resp = api_get(f"/api/admin/sessions/{_seg(username)}/{_seg(session_file)}/download")
    _handle_error(resp, "sessions download")

    target = output or Path(session_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with target.open("wb") as fh:
        for chunk in resp.iter_bytes():
            fh.write(chunk)
            n += len(chunk)
    typer.echo(f"Wrote {n} bytes to {target}")


@sessions_app.command("kpis")
def kpis(
    since: str = typer.Option("7d", "--since"),
    anchor: str = typer.Option("uploaded", "--anchor", help="Window anchor: uploaded|started"),
    user: str | None = typer.Option(None, "--user", "-u"),
    source: str | None = typer.Option(
        None,
        "--source",
        help="Where the session came from: 'chat' (exported web chat), 'cli' (every coding-agent session), 'upload' (an uploaded transcript) or 'telemetry' (received over OpenTelemetry). All by default.",
    ),
    outcome: str | None = typer.Option(
        None, "--outcome", help="Verdict: succeeded | failed | unknown. Needs Postgres."
    ),
    category: str | None = typer.Option(None, "--category", help="Conversation Category, by id or name; '__unplaced__' for analysed conversations with none. "
        "Needs Postgres."),
    errors_only: bool = typer.Option(False, "--errors"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show top-level numbers (sessions, distinct users, error rate, spend)."""
    params = {"since_minutes": _parse_since(since), "anchor": anchor}
    if user:
        params["username"] = user
    if source:
        params["source"] = source
    if outcome:
        params["outcome"] = outcome
    if category:
        params["category"] = category
    if errors_only:
        params["only_errors"] = "true"
    resp = api_get("/api/admin/sessions/kpis", params=params)
    _handle_error(resp, "sessions kpis")
    data = resp.json()
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2))
        return
    typer.echo(f"Sessions:           {data.get('sessions_total', 0):,}")
    typer.echo(f"Distinct users:     {data.get('distinct_users', 0):,}")
    typer.echo(f"Sessions w/ errors: {data.get('error_sessions', 0):,}")
    typer.echo(f"Tool calls total:   {data.get('tool_calls_total', 0):,}")
    typer.echo(f"Tool errors total:  {data.get('tool_errors_total', 0):,}")
    typer.echo(f"Tool error rate:    {data.get('tool_error_rate', 0) * 100:.2f}%")
    # Which tools actually failed, inside THIS filter — the rate above says
    # how much failed, never what.
    for tool in data.get("failing_tools") or []:
        typer.echo(
            f"  ! {tool['tool_name']:<20} {tool['errors']:>5} of {tool['invocations']:<6} ({tool['rate'] * 100:.1f}%)"
        )
    typer.echo(f"Tokens total:       {data.get('tokens_total', 0):,}")
    # `session_coverage` says how much of the window was measured: `none` -> the server
    # withheld it because no session in the window has usage recorded, and
    # `partial` -> it is a floor. Printing a bare number for either would
    # report unknown spend as a bill.
    coverage = data.get("session_coverage")
    measured, unmeasured = data.get("measured_sessions", 0), data.get("unmeasured_sessions", 0)
    if coverage == "none":
        typer.echo(f"Cost total:         — (0 of {measured + unmeasured} sessions have usage recorded)")
    elif coverage == "partial":
        typer.echo(
            f"Cost total:         ≥ {_fmt_cost(data.get('cost_usd_total'))} "
            f"({measured} of {measured + unmeasured} sessions measured)"
        )
    else:
        typer.echo(f"Cost total:         {_fmt_cost(data.get('cost_usd_total'))}")
    per_model = data.get("per_model_sessions") or 0
    if data.get("cost_basis") == "per_model":
        typer.echo("                    (each session priced per model, from its recorded turns)")
    elif data.get("cost_basis") == "primary_model" and per_model:
        typer.echo(
            f"                    ({per_model} session(s) priced per model from recorded turns, "
            "the rest at their primary model's rates)"
        )
    elif data.get("cost_basis") == "primary_model":
        typer.echo("                    (each session priced at its primary model's rates)")
    guessed = data.get("default_priced_sessions") or 0
    if guessed:
        typer.echo(
            f"                    ({guessed} session(s) on an unrecognized model, "
            "charged at the fallback guardrail rate — an upper bound)"
        )
    dur = data.get("duration_seconds") or {}
    if dur.get("p50") is not None:
        typer.echo(
            f"Session length:     p50 {_fmt_duration(int(dur['p50']))} · p95 {_fmt_duration(int(dur.get('p95') or 0))}"
        )
    if data.get("cache_accounting") == "unknown":
        # A transcript that never recorded cache tokens is stored as zero, so
        # every figure above is a floor — say it rather than let the number
        # read as a bill. `agnes admin telemetry chat-cost` answers per-turn cache
        # accounting for chat sessions.
        typer.echo("                    (cache tokens unrecorded on some sessions — costs are a floor)")
