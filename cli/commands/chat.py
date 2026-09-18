"""`agnes chat` — CLI surface for chat.

Independent things live under one `chat` verb:

  - `agnes chat skills [--json]` — mirrors `GET /api/chat/skills`, the
    server-normalized skills + commands catalog that backs the web chat
    composer's slash menu (see `app/chat/skills_catalog.py`).
  - `agnes chat upload <file> [--kind data|image|document]
      [--as-table NAME] [--json]` — upload a local file into your chat
    workspace via `POST /api/chat/uploads`.

  - `agnes chat <slug> [--once "<prompt>" [--json]]` — the V1c terminal thin
    client: an interactive, streaming REPL over one composed agent's V1b
    session API (`POST /api/v1/agents/{slug}/sessions` +
    `POST /api/v1/sessions/{id}/messages` SSE, `app/api/agent_sessions.py` +
    `app/api/agent_sse.py`'s AG-UI event vocabulary). A pure client of that
    public API — no privileged backchannel, same auth (session token or
    agent PAT) as every other `agnes agent *` subcommand.

Dispatch note: `chat_app` is a Typer *group* with one real subcommand
(`skills`) but the REPL is invoked as a bare positional argument
(`agnes chat <slug>`), not a named subcommand — Click doesn't let a Group
have both an argument-taking callback and named subcommands without one
shadowing the other (a positional `slug` argument on the callback would
swallow the literal token "skills" before subcommand resolution ever runs).
`_ChatGroup` below resolves this the way `click-default-group` does: the
REPL lives in a hidden `_repl` command, and `_ChatGroup.parse_args`
transparently redirects any first token that ISN'T a registered subcommand
name to it. The sharp edge this creates: an agent literally named `skills`
is shadowed by `agnes chat skills` (the catalog command wins) — and by any
future subcommand this group grows. The escape hatch is `agnes chat
--agent <slug>`, handled in `_ChatGroup.parse_args` before subcommand
resolution so it can never be shadowed; called out in both the group's
`--help` epilog and `_repl`'s own help text.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import typer
from typer.core import TyperGroup

from cli.client import AgnesTransportError, ApiSseError, api_delete, api_get, api_post, api_post_sse
from cli.error_render import render_error


class _ChatGroup(TyperGroup):
    """Redirect an unrecognized first token to the hidden `_repl` command.

    `agnes chat skills` still dispatches to the real `skills` subcommand
    (it IS in `self.commands`); `agnes chat research-bot --once hi` becomes
    `agnes chat _repl research-bot --once hi` under the hood. A leading
    option (e.g. `agnes chat --help`) is left alone so group-level help
    still works.

    Escape hatch: `agnes chat --agent <slug>` (or `--agent=<slug>`) always
    addresses an agent regardless of name collisions with a real
    subcommand (e.g. an agent literally named `skills`) or any future
    subcommand this group grows — it's handled here, before subcommand
    resolution, so it can never be shadowed.
    """

    def parse_args(self, ctx: typer.Context, args: list[str]) -> list[str]:
        if args and (args[0] == "--agent" or args[0].startswith("--agent=")):
            if args[0] == "--agent":
                if len(args) < 2:
                    typer.echo("Error: --agent requires an agent slug.", err=True)
                    raise typer.Exit(2)
                slug, rest = args[1], args[2:]
            else:
                slug, rest = args[0][len("--agent=") :], args[1:]
            return super().parse_args(ctx, ["_repl", slug, *rest])
        if args and (args[0] == "--session" or args[0].startswith("--session=")):
            # Same escape-hatch shape as --agent: forwarded before subcommand
            # resolution so a resume can never be shadowed by a subcommand name.
            if args[0] == "--session":
                if len(args) < 2:
                    typer.echo("Error: --session requires a session id.", err=True)
                    raise typer.Exit(2)
                sid, rest = args[1], args[2:]
            else:
                sid, rest = args[0][len("--session=") :], args[1:]
            return super().parse_args(ctx, ["_repl", "--session", sid, *rest])
        if args and args[0] not in self.commands and not args[0].startswith("-"):
            args = ["_repl", *args]
        return super().parse_args(ctx, args)


chat_app = typer.Typer(
    cls=_ChatGroup,
    help="Streaming terminal chat with a composed agent, plus the skills/commands catalog.",
    epilog=(
        'Usage: agnes chat <slug> [--once "<prompt>" [--json]]\n\n'
        "Starts an interactive REPL against agent <slug> over its streaming "
        "session API; --once sends one prompt non-interactively (scriptable) "
        "and exits. If <slug> collides with a subcommand name (e.g. an agent "
        "named 'skills'), use `agnes chat --agent <slug>` instead — it always "
        "addresses the agent.\n\n"
        "Disconnecting (killing this process, a network drop) does NOT stop "
        "the run or refund budget — only Ctrl-C (which cancels the turn) or "
        "/exit does. A gap between messages longer than the server's "
        "paused-sandbox TTL (operator-configured, default 7 days) gets the "
        "idle sandbox reclaimed in the background; the next message still "
        "works but loses any in-sandbox state.\n\n"
        "agnes chat --session <id> resumes an existing session instead of "
        "opening a new one. agnes chat sessions lists your conversations."
    ),
)


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:
        body = {}
    detail = body.get("detail") if isinstance(body, dict) else None
    msg = detail if isinstance(detail, str) and detail else (resp.text or f"HTTP {resp.status_code}")
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


@chat_app.command("skills")
def chat_skills(
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List skills + slash commands invokable in your web chat sandbox.

    Merges the bundled chat workspace-template skills with your
    RBAC-filtered marketplace/store plugin skills (marketplace wins name
    clashes) — the same set installed into your live chat sandbox.
    """
    resp = api_get("/api/chat/skills")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json() or {}

    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return

    skills: list[dict] = body.get("skills", [])
    commands: list[dict] = body.get("commands", [])

    if not skills and not commands:
        typer.echo("No skills or commands available.")
        return

    if skills:
        typer.echo("Skills:")
        name_w = max(len("NAME"), max((len(s.get("name", "")) for s in skills), default=4))
        for s in skills:
            desc = s.get("description") or ""
            typer.echo(f"  {s.get('name', ''):<{name_w}}  [{s.get('source', '')}]  {desc}")

    if commands:
        if skills:
            typer.echo("")
        typer.echo("Commands:")
        for c in commands:
            desc = c.get("description") or ""
            typer.echo(f"  {c.get('name', ''):<20}  {desc}")


def _ms(value: object) -> str:
    """``1234`` -> ``1.2s``; ``None`` (no timed completion) -> ``n/a``."""
    if not isinstance(value, (int, float)):
        return "n/a"
    return f"{value / 1000:.1f}s"


@chat_app.command("cost")
def chat_cost(
    chat_id: str = typer.Argument(..., help="Conversation id, e.g. from the /chats page URL."),
    window: str = typer.Option("all", "--window", help="1d|7d|30d|all — default is the whole conversation."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """What one of YOUR OWN conversations has cost so far (TEAG-28).

    Mirrors ``GET /api/chat/sessions/<chat_id>/cost`` — the self-service
    counterpart of the admin-only ``agnes admin usage chat-cost``, scoped to
    one conversation you own. 404 if the conversation isn't yours (or
    doesn't exist); 501 if this instance's app-state backend is still
    DuckDB, since the prompt-cache figures behind this measurement are
    Postgres-only.

    Priced by the model each turn actually ran on, cached vs uncached reads
    reported separately (a cached prefix re-read costs a fraction of the
    same volume of fresh input) — see `agnes admin usage chat-cost --help`
    for the full explanation of why that split matters.
    """
    if window not in ("1d", "7d", "30d", "all"):
        typer.echo(f"Error: window must be 1d|7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)

    resp = api_get(f"/api/chat/sessions/{chat_id}/cost", params={"window": window})
    if resp.status_code == 404:
        typer.echo(
            f"Error (404): no such conversation, or it isn't yours: {chat_id}",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code == 501:
        typer.echo(
            "Error (501): this instance's app-state backend is still DuckDB — "
            "per-session cost needs the Postgres backend (see docs/migrations.md).",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()

    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return

    t = data.get("totals") or {}
    share = t.get("cached_input_share")
    share_str = f"{share:.1%}" if isinstance(share, (int, float)) else "n/a"
    typer.echo(f"Conversation {chat_id} — window {data.get('window', window)}")
    typer.echo(
        f"  total: ${t.get('cost_usd', 0):.4f}   "
        f"in {t.get('input_tokens', 0):,}   out {t.get('output_tokens', 0):,}   "
        f"cache read {t.get('cache_read_tokens', 0):,}   cache write {t.get('cache_creation_tokens', 0):,}"
    )
    typer.echo(f"  share of read input served from cache: {share_str}")
    if t.get("llm_calls"):
        typer.echo(
            f"  llm: {t.get('llm_calls', 0):,} completions   "
            f"avg {_ms(t.get('avg_completion_ms'))} per completion   "
            f"avg first byte {_ms(t.get('avg_ttfb_ms'))}"
        )

    sessions = data.get("sessions") or []
    if not sessions:
        typer.echo("  (no assistant messages in this window)")
    elif len(sessions) > 1:
        # More than one row only happens when the conversation switched
        # models mid-way — break the total down per model actually used.
        typer.echo("")
        typer.echo(f"  {'model':<20} {'msgs':>5} {'cost':>10}  cache")
        for row in sessions:
            typer.echo(
                f"  {str(row.get('model') or '-')[:19]:<20} "
                f"{row.get('messages', 0):>5} "
                f"${row.get('cost_usd', 0):>9.4f}  {row.get('cache_accounting', '?')}"
            )

    for note in data.get("notes") or []:
        typer.echo("")
        typer.echo(f"  note: {note}")


@chat_app.command("upload")
def chat_upload(
    file: Path = typer.Argument(..., help="Local file to upload into your chat workspace."),
    kind: str = typer.Option(
        "data",
        "--kind",
        help="File kind: data | image | document",
    ),
    as_table: str | None = typer.Option(
        None,
        "--as-table",
        help="Register uploaded data file as a workspace-local queryable table with this name.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON response."),
) -> None:
    """Upload a local file into your chat workspace (POST /api/chat/uploads).

    The file lands in your per-user workspace ``uploads/`` folder and is
    available to Claude in your next chat sandbox session.

    For data files (CSV, parquet, XLSX) pass ``--as-table NAME`` to register
    the file as a workspace-local queryable table so ``agnes query`` can reach
    it in-session without an admin table-registry entry.

    Examples::

        agnes chat upload data.csv --kind data --as-table my_data
        agnes chat upload report.pdf --kind document
        agnes chat upload chart.png --kind image --json
    """
    if not file.exists():
        typer.echo(
            f"Error: file '{file}' not found. Check the path and try again.",
            err=True,
        )
        raise typer.Exit(1)

    valid_kinds = {"data", "image", "document"}
    if kind not in valid_kinds:
        typer.echo(
            f"Error: unknown kind '{kind}'. Choose one of: {', '.join(sorted(valid_kinds))}",
            err=True,
        )
        raise typer.Exit(1)

    data: dict[str, str] = {"kind": kind}
    if as_table is not None:
        data["register_as_table"] = "true"
        data["table_name"] = as_table

    with file.open("rb") as fh:
        resp = api_post(
            "/api/chat/uploads",
            files={"file": (file.name, fh, _guess_content_type(file))},
            data=data,
        )

    if resp.status_code != 200:
        _fail(resp)

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return

    typer.echo(f"Uploaded: {body.get('filename')}  ({body.get('size_bytes', 0):,} bytes)")
    if body.get("table_name"):
        typer.echo(f"  Registered as table: {body['table_name']}")
    typer.echo(f"  Workspace path: {body.get('workspace_path')}")
    hint = body.get("hint")
    if hint:
        typer.echo(f"  Hint: {hint}")


@chat_app.command("sessions")
def chat_sessions(
    limit: int | None = typer.Option(
        None,
        "--limit",
        min=1,
        help=(
            "Show at most N rows, in server order (pinned first, then recency). "
            "Interim: this route returns the full list, so the cut is made locally and "
            "the output says how many of how many it shows; it switches to server-side "
            "paging once the server offers it."
        ),
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the server rows verbatim as a JSON array."),
) -> None:
    """List your conversations (GET /api/chat/sessions), the same rows the web history rail shows.

    Server-only: conversations live in the server's app-state and are never
    mirrored locally by `agnes pull`, so this command has no `--scope` —
    there is no local scope for it to select. Every run is server-side and
    says so (`source: server`).

    `--limit` is a local cut of the full response for now: `GET /api/chat/
    sessions` takes no limit/cursor yet, so the rows all arrive and the
    command slices them, disclosing the cut (`showing N of M`) rather than
    pretending the scope was complete. It moves to server-side paging as
    soon as the route offers it; the flag's meaning to a user does not
    change when it does. See the command-UX playbook's server-only
    exemption list.

    Rows with agent_id null are web conversations without an agent; they
    cannot be resumed with `agnes chat --session` yet. An agent literally
    named 'sessions' is addressed with `agnes chat --agent sessions`.
    """
    resp = api_get("/api/chat/sessions")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    total = len(rows)
    truncated = limit is not None and limit < total
    if truncated:
        rows = rows[:limit]
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        if truncated:
            # Command-UX rule: silent partial scope is forbidden. `--json`
            # stdout stays a bare array (per the documented contract), so
            # the disclosure goes to stderr instead.
            typer.echo(f"note: showing {len(rows)} of {total} conversations (--limit)", err=True)
        return
    if not rows:
        typer.echo("No conversations yet. Start one with: agnes chat <slug>")
        typer.echo("source: server")
        return
    typer.echo(f"{'ID':<36}  {'AGENT_ID':<36}  {'LAST MESSAGE':<25}  {'MSGS':>4}  {'SURFACE':<8}  TITLE")
    for r in rows:
        typer.echo(
            f"{r.get('id', ''):<36}  {(r.get('agent_id') or '(none)'):<36}  "
            f"{(r.get('last_message_at') or '-'):<25}  {r.get('message_count', 0):>4}  "
            f"{r.get('surface', ''):<8}  {r.get('title') or '(untitled)'}"
        )
    if truncated:
        typer.echo(f"source: server (showing {len(rows)} of {total})")
    else:
        typer.echo("source: server")


def _guess_content_type(path: Path) -> str:
    """Return a plausible MIME type for a file based on its extension."""
    _MAP = {
        ".csv": "text/csv",
        ".parquet": "application/octet-stream",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel",
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".doc": "application/msword",
    }
    return _MAP.get(path.suffix.lower(), "application/octet-stream")


# ---------------------------------------------------------------------------
# `agnes chat <slug>` — streaming terminal REPL over the V1b session API
# (V1c Task 6)
# ---------------------------------------------------------------------------


def _dim(text: str) -> str:
    return f"\033[2m{text}\033[0m"


# ---------------------------------------------------------------------------
# The ```next_actions wire trailer
# ---------------------------------------------------------------------------
# The sandbox workspace prompt asks the agent to end every answer with a
# fenced ```next_actions block; the web chat lifts it into one-click
# follow-up buttons. The AG-UI wire format itself deliberately keeps the
# fence — a programmatic consumer of the agent API is exactly the caller
# the machine-readable form exists for, the same line the server draws for
# the ``sources`` fence in ``app.chat.sources.strip_block`` — so the strip
# happens HERE, at render time, in the one AG-UI client that puts the
# stream in front of a human. `--once --json` stays raw for that same
# reason, and the ``sources`` fence stays visible on purpose: provenance
# is readable in a terminal; button chrome is not.
#
# Twin of ``app.chat.sources.strip_next_actions_block`` and chat.js's
# ``extractNextActions`` (the CLI ships standalone and never imports
# ``app.*``): same tolerant opener, same linear ``find``-based close scan,
# same "an unterminated opener is not a block" rule.
_NEXT_ACTIONS_OPEN_RE = re.compile(r"```next_actions[ \t]*\r?\n", re.IGNORECASE)
_NEXT_ACTIONS_CLOSE = "```"

#: How much buffer tail is worth holding while it could still grow into the
#: opener (see ``_possible_opener_start``): the opener itself plus slack for
#: its optional trailing whitespace/CR. A "fence" that hasn't resolved within
#: this window is not the trailer and is released.
_OPENER_HOLD_WINDOW = 64

#: Cap on how many persisted messages `_run_interactive` prints when resuming
#: a session (see `_print_resume_history`) — the same idea as `--jsonl`'s
#: `SESSION` replay, but bounded so a long-lived resumed conversation doesn't
#: dump its entire history into the terminal on every `agnes chat --session`.
REPL_HISTORY_MAX = 20


def _strip_next_actions(text: str) -> str:
    """``text`` without its complete ```next_actions blocks (final content)."""
    out = text
    while True:
        m = _NEXT_ACTIONS_OPEN_RE.search(out)
        if not m:
            return out.rstrip()
        close = out.find(_NEXT_ACTIONS_CLOSE, m.end())
        if close == -1:
            return out.rstrip()
        out = out[: m.start()] + out[close + len(_NEXT_ACTIONS_CLOSE) :]


def _is_opener_prefix(s: str) -> bool:
    """Could ``s`` still be the START of a ```next_actions opener once more
    characters arrive? (``s`` begins at a backtick; a newline would already
    have completed the opener and matched the regex instead.)"""
    head = "```next_actions"
    sl = s.lower()
    if len(sl) <= len(head):
        return head.startswith(sl)
    if not sl.startswith(head):
        return False
    return re.fullmatch(r"[ \t]*\r?", sl[len(head) :]) is not None


def _possible_opener_start(text: str) -> int:
    """Index where a suffix begins that could still grow into the opener;
    ``len(text)`` when nothing needs holding."""
    lo = max(0, len(text) - _OPENER_HOLD_WINDOW)
    for p in range(lo, len(text)):
        if text[p] == "`" and _is_opener_prefix(text[p:]):
            return p
    return len(text)


class _NextActionsStreamGate:
    """Withholds a ```next_actions trailer from LIVE terminal output.

    Streaming cannot un-print, so text is held from the first character that
    could still grow into the trailer's opening fence and released the moment
    it turns out to be ordinary prose or code (deltas can split anywhere —
    the SSE mapper forwards the runner's token chunks verbatim). A completed
    trailer is dropped without ever being written; at end-of-turn an
    unterminated opener is released — an unterminated opener is not a block,
    and swallowing it would eat a truncated answer's tail.
    """

    def __init__(self, write: Any) -> None:
        self._write = write
        self._buf = ""  # unreleased tail of the stream

    def feed(self, delta: str) -> None:
        self._buf += delta
        self._release(final=False)

    def flush(self) -> None:
        """Release everything held — a tool line is about to print, and
        interleaving withheld text after it would reorder the transcript."""
        self._release(final=True)

    def end(self) -> None:
        """End of turn: drop a completed trailer, release anything else."""
        self._release(final=True)

    def _release(self, *, final: bool) -> None:
        buf = self._buf
        out: list[str] = []
        while True:
            m = _NEXT_ACTIONS_OPEN_RE.search(buf)
            if m:
                close = buf.find(_NEXT_ACTIONS_CLOSE, m.end())
                if close != -1:
                    # Complete trailer: release what precedes it, drop the
                    # block, keep scanning (another block may follow).
                    out.append(buf[: m.start()])
                    buf = buf[close + len(_NEXT_ACTIONS_CLOSE) :]
                    continue
                if final:
                    out.append(buf)
                    buf = ""
                else:
                    out.append(buf[: m.start()])
                    buf = buf[m.start() :]
                break
            hold = len(buf) if final else _possible_opener_start(buf)
            out.append(buf[:hold])
            buf = buf[hold:]
            break
        self._buf = buf
        released = "".join(out)
        if released:
            self._write(released)


#: Message set on `.error` when the SSE stream ends (generator exhausted,
#: connection closed cleanly by the server) without ever emitting a
#: `RUN_FINISHED` or `RUN_ERROR` terminal event. The server's own
#: `_event_stream` (`app/api/agent_sessions.py`) breaks out on
#: `StopAsyncIteration` — sandbox died, manager detached — with no terminal
#: event of its own, and that looks identical on the wire to an ordinary
#: mid-stream connection drop. Either way, the caller must not treat this
#: as a successful turn.
TRUNCATED_STREAM_MESSAGE = (
    "stream ended without a terminal event — the run may still be in progress or the sandbox ended"
)


@dataclass
class TurnResult:
    """Outcome of consuming one turn's SSE stream.

    Exactly one of ``http_error`` / ``cancelled`` / ``error`` /
    ``transport_error`` is set on a non-clean turn; all are
    ``None``/``False`` on a plain `RUN_FINISHED`. ``error`` is also set
    (to ``TRUNCATED_STREAM_MESSAGE``) when the stream ends without either
    terminal event — see that constant's docstring.
    """

    events: list[dict] = field(default_factory=list)
    answer: str = ""
    error: str | None = None
    http_error: tuple[int, Any] | None = None
    cancelled: bool = False
    transport_error: AgnesTransportError | None = None


def _best_effort_cancel(session_id: str) -> None:
    """C7/C8: on Ctrl-C, tell the server to actually stop the run — a mere
    client-side disconnect does NOT stop it or refund budget (only
    `/cancel` does). Best-effort: a failure here must not crash the REPL;
    the reaper is the fallback.

    Catches `BaseException`, not `Exception`, by design: this runs from
    inside `_send_turn`'s `except KeyboardInterrupt:` handler, so a SECOND
    Ctrl-C landing on this blocking POST would otherwise raise a fresh
    `KeyboardInterrupt` right here, escape the handler mid-cleanup, and
    crash the whole REPL with a raw traceback instead of the one clean
    "Cancelled." line. There is deliberately no distinct "force quit"
    gesture on double Ctrl-C — it's equivalent to a single Ctrl-C (one
    best-effort cancel attempt, then back to the prompt). `/exit` or
    Ctrl-D is the intentional way to leave the REPL.
    """
    try:
        api_post(f"/api/v1/sessions/{session_id}/cancel", timeout=10.0)
    except BaseException:
        pass


def _best_effort_delete_session(session_id: str) -> None:
    """C8: `/exit` (or falling off the end of `--once`) best-effort frees
    the sandbox via DELETE. A bare disconnect (killing this process,
    network drop) does NOT do this — the session is left for the server's
    own idle/paused reaper to reclaim on its own schedule."""
    try:
        api_delete(f"/api/v1/sessions/{session_id}", timeout=10.0)
    except Exception:
        pass


def _render_session_error(status: int, body: Any) -> str:
    msg = render_error(status, body)
    if status == 404:
        msg += "\n  List your agents with: agnes agent list"
    return msg


def _open_session(slug: str) -> tuple[str, None] | tuple[None, tuple[int, Any, str]]:
    """`POST /api/v1/agents/{slug}/sessions` — open a fresh session.

    Returns ``(session_id, None)`` on 201, else ``(None, (status, body,
    rendered_message))`` where ``rendered_message`` already includes the
    404 "agent not found" hint.
    """
    resp = api_post(f"/api/v1/agents/{slug}/sessions", json={})
    if resp.status_code == 201:
        return resp.json()["session_id"], None
    try:
        body = resp.json()
    except Exception:
        body = resp.text
    return None, (resp.status_code, body, _render_session_error(resp.status_code, body))


def _resume_session(session_id: str) -> tuple[dict, None] | tuple[None, tuple[int, Any, str]]:
    """`GET /api/v1/sessions/{id}` — resume an existing session.

    Returns ``(body, None)`` on 200, else ``(None, (status, body,
    rendered_message))``. The 404 hint is distinct from `_open_session`'s —
    it explains the several reasons a resume can fail (not yours, agent
    deleted, ...) and points at `agnes chat sessions`.
    """
    resp = api_get(f"/api/v1/sessions/{session_id}")
    if resp.status_code == 200:
        return resp.json(), None
    try:
        body = resp.json()
    except Exception:
        body = resp.text
    msg = render_error(resp.status_code, body)
    if resp.status_code == 404:
        msg += (
            "\n  Session unavailable: it does not exist, is not yours, has no agent, "
            "or its agent was deleted. See: agnes chat sessions"
        )
    return None, (resp.status_code, body, msg)


def _iter_turn_events(session_id: str, text: str, *, with_ids: bool = False, on_headers=None):
    """Thin wrapper over `api_post_sse` for one turn's SSE stream.

    Exists so both renderers (the live REPL and a future `--jsonl` mode)
    import one name, and tests keep patching one name
    (`cli.commands.chat.api_post_sse`) — this wrapper resolves that module
    global at call time rather than binding it at import time.
    """
    return api_post_sse(
        f"/api/v1/sessions/{session_id}/messages",
        json={"input": text},
        with_ids=with_ids,
        on_headers=on_headers,
    )


def _send_turn(session_id: str, text: str, *, live_render: bool) -> TurnResult:
    """Send one turn and consume its AG-UI SSE stream to completion.

    Renders live (unless ``live_render=False``, the `--once --json` path,
    which only needs the raw event list): `TEXT_MESSAGE_CONTENT` deltas
    stream to stdout through the ```next_actions gate (see
    `_NextActionsStreamGate` — button chrome never reaches the terminal;
    `.events` and `.answer` keep the raw wire text), `TOOL_CALL_START`
    prints a dim `⚙ <name>` line, `RUN_FINISHED` ends the turn cleanly,
    `RUN_ERROR` ends it with `.error` set. `TOOL_CALL_END` is collected
    into `.events` for `--json` but not rendered.

    `TEXT_MESSAGE_END` carries the turn's full, authoritative answer
    (`app/api/agent_sse.py` maps it off the runner's trailing
    `assistant_message` frame's `content` field) but is normally redundant
    with the `TEXT_MESSAGE_CONTENT` deltas already streamed and printed —
    UNLESS no non-blank deltas ever arrived this turn. That happens whenever the
    backend answers without incremental streaming: the
    `AGNES_RUNNER_FAKE_AGENT=1` test/dev runner's `echo:` reply, and the
    real runner's idle-watchdog partial-save (`app/chat/runner.py`,
    `_run_turn`'s `if partial: _emit({"type": "assistant_message", ...})`)
    both emit a single `assistant_message` with no preceding `token` frame.
    On that shape, `TEXT_MESSAGE_CONTENT`-only accumulation stays empty and
    the turn reports "(no answer)" despite the answer having arrived intact
    — so `TEXT_MESSAGE_END.content` is kept as a fallback and, when nothing
    streamed live, printed here as the one chance to show it.

    C7 (Ctrl-C mid-stream): Python's default SIGINT disposition already
    raises `KeyboardInterrupt` at whatever blocking read is in flight
    inside `api_post_sse`'s httpx stream — no separate `signal.signal()`
    registration is needed to *get* the interrupt, only to *handle* it
    here before it reaches Click's top-level Abort/exit machinery
    (`cli/main.py::main()` re-raises a bare `KeyboardInterrupt`, which
    would otherwise kill the whole `agnes chat` process instead of just
    this turn). On catch: stop consuming immediately, best-effort POST
    `/cancel`, and return a `cancelled` result so the REPL loop can redraw
    its prompt — never a half-read stream or a wedged terminal.

    Truncated streams: a `RUN_FINISHED`/`RUN_ERROR` terminal event is the
    only signal that the run actually completed. If the underlying
    generator is exhausted (server closed the connection, or the sandbox
    died mid-run — `app/api/agent_sessions.py`'s `_event_stream` breaks on
    `StopAsyncIteration` with no terminal event of its own) without one
    ever arriving, that is indistinguishable on the wire from a clean
    finish except for the missing terminal event — so it is reported as an
    error (`TRUNCATED_STREAM_MESSAGE`), never as a quiet success.

    Transport errors: `api_post_sse` raises `AgnesTransportError` for
    httpx-level failures (connect refused, read timeout, connection reset).
    Caught here (rather than left to propagate) so a single flaky turn
    doesn't unwind the interactive REPL's loop — see `_run_interactive`,
    which renders `.transport_error` and keeps the session and prompt,
    mirroring how it handles Ctrl-C.
    """
    events: list[dict] = []
    answer_parts: list[str] = []
    final_content: str | None = None
    error_message: str | None = None
    terminal_seen = False

    def _stdout_write(s: str) -> None:
        sys.stdout.write(s)
        sys.stdout.flush()

    # Live rendering goes through the trailer gate (see the section comment
    # on _NextActionsStreamGate): raw deltas still land in ``answer_parts``
    # and ``events`` untouched — only what reaches the terminal is filtered.
    gate = _NextActionsStreamGate(_stdout_write) if live_render else None

    def _answer() -> str:
        # Deltas are the normal case; the trailing full-content event only
        # wins when nothing VISIBLE streamed incrementally (see the
        # docstring above). Blank/whitespace-only deltas (an empty `token`
        # frame maps to `delta: ""`) count as nothing streamed — the same
        # predicate gates the live fallback print below, so the two can
        # never disagree and swallow the answer silently.
        streamed = "".join(answer_parts)
        if streamed.strip():
            return streamed
        return final_content or streamed

    gen = _iter_turn_events(session_id, text)
    try:
        for event in gen:
            events.append(event)
            etype = event.get("type")
            if etype == "TEXT_MESSAGE_CONTENT":
                delta = event.get("delta") or ""
                answer_parts.append(delta)
                if gate is not None:
                    gate.feed(delta)
            elif etype == "TEXT_MESSAGE_END":
                content = event.get("content")
                if content:
                    final_content = content
                    # Same predicate as `_answer()`: all-blank deltas mean
                    # nothing visible was rendered, so this is still the
                    # one chance to show the answer. Checking the list
                    # (`not answer_parts`) instead would skip the print
                    # after a single empty delta while `_answer()` still
                    # returned this content — success with silent output.
                    if live_render and not "".join(answer_parts).strip():
                        # The one print of non-streamed content — strip the
                        # trailer like the live gate does for deltas.
                        sys.stdout.write(_strip_next_actions(content))
                        sys.stdout.flush()
            elif etype == "TOOL_CALL_START":
                if gate is not None:
                    gate.flush()
                if live_render:
                    name = event.get("name") or "tool"
                    sys.stdout.write(f"\n{_dim(f'⚙ {name}')}\n")
                    sys.stdout.flush()
            elif etype == "RUN_FINISHED":
                terminal_seen = True
                break
            elif etype == "RUN_ERROR":
                terminal_seen = True
                error_message = event.get("message") or "run error"
                # Do NOT break: the runner's idle-watchdog partial-save
                # emits `error` FIRST and only then the partial
                # `assistant_message` + `done` (RUN_ERROR →
                # TEXT_MESSAGE_END → RUN_FINISHED on the wire). Draining
                # the rest of the stream lets that trailing END populate
                # the answer, so the user gets the partial text next to
                # the error instead of losing it. Streams that close
                # right after the error just exhaust the generator.
    except ApiSseError as exc:
        return TurnResult(events=events, answer=_answer(), http_error=(exc.status_code, exc.body))
    except AgnesTransportError as exc:
        return TurnResult(events=events, answer=_answer(), transport_error=exc)
    except KeyboardInterrupt:
        _best_effort_cancel(session_id)
        return TurnResult(events=events, answer=_answer(), cancelled=True)
    finally:
        # Runs on every exit — clean finish, Ctrl-C, transport error — so
        # text the gate was still holding is never lost: a completed trailer
        # is dropped, anything else (an unterminated opener included) prints.
        if gate is not None:
            gate.end()
        close = getattr(gen, "close", None)
        if callable(close):
            close()
    if not terminal_seen:
        error_message = TRUNCATED_STREAM_MESSAGE
    return TurnResult(events=events, answer=_answer(), error=error_message)


def _render_turn_error(result: TurnResult) -> None:
    if result.http_error is not None:
        status, body = result.http_error
        msg = render_error(status, body)
        if status == 409:
            msg += (
                "\n  A previous turn on this session is still running — "
                "wait for it to finish before sending another message."
            )
        typer.echo(msg, err=True)
    elif result.cancelled:
        typer.echo("Cancelled.", err=True)
    elif result.transport_error is not None:
        exc = result.transport_error
        typer.echo(f"Error: {exc.user_message}", err=True)
        if exc.hint:
            typer.echo(exc.hint, err=True)
    elif result.error is not None:
        typer.echo(f"Error: {result.error}", err=True)


def _print_resume_history(messages: list[dict]) -> None:
    """Replay a resumed session's persisted messages before the first prompt.

    ``messages`` is `_resume_session`'s `body["messages"]` — chronological,
    each `{id, role, content, tool_calls, created_at}` (see
    `app/api/agent_sessions.py::get_session`). Only called with a non-empty
    list (see the `if history:` guard at the call site), so the "Resuming
    with ..." line always has something to report.

    Capped to the last `REPL_HISTORY_MAX` messages — the count in the
    "Resuming with N ..." / "last M of N" line is always the total before
    capping, matching what a follow-up `agnes chat sessions` / web view
    would show. A message with empty `content` (a tool-call-only turn) is
    skipped entirely rather than printed as an empty line.

    An assistant message's persisted `content` still carries its trailing
    ```next_actions fenced block — the live REPL only strips that from
    streamed deltas (see `_strip_next_actions`), and the web UI strips it at
    render time, but the raw persisted row is untouched. Reuse the same
    `_strip_next_actions` here so a resumed history doesn't dump that button
    chrome into the terminal. A message that was ONLY a next_actions block
    strips down to empty and is skipped like any other empty-content
    message.
    """
    total = len(messages)
    if total > REPL_HISTORY_MAX:
        typer.echo(f"Resuming with the last {REPL_HISTORY_MAX} of {total} earlier messages")
        window = messages[-REPL_HISTORY_MAX:]
    else:
        typer.echo(f"Resuming with {total} earlier message(s)")
        window = messages
    for msg in window:
        content = msg.get("content")
        role = msg.get("role")
        if role == "assistant" and content:
            content = _strip_next_actions(content)
        if not content:
            continue
        prefix = "you" if role == "user" else "agnes" if role == "assistant" else str(role)
        typer.echo(f"{prefix}: {content}")
    typer.echo("")


def _run_interactive(session_id: str, label: str, *, owned: bool, history: list[dict] | None = None) -> None:
    typer.echo(f"Chatting with '{label}' — session {session_id}.")
    typer.echo("Type a message and press enter. /exit or Ctrl-D to quit; Ctrl-C cancels an in-flight turn.")
    if history:
        _print_resume_history(history)
    try:
        while True:
            try:
                line = input("> ")
            except EOFError:
                typer.echo("")
                break
            except KeyboardInterrupt:
                # Ctrl-C at the bare prompt (no turn in flight) — redraw
                # the prompt rather than exiting the whole REPL, matching
                # ordinary interactive-shell behavior.
                typer.echo("")
                continue
            stripped = line.strip()
            if not stripped:
                continue
            if stripped in ("/exit", "/quit"):
                break
            result = _send_turn(session_id, stripped, live_render=True)
            typer.echo("")  # newline after streamed text (or nothing, if none arrived)
            # M2: a transient transport error (`.transport_error`) is
            # rendered and swallowed right here — same as `.cancelled` —
            # so the loop keeps going and the session survives. Only
            # falling out of this `while` (`/exit`, EOF, or an
            # unhandled exception) reaches the `finally` below and frees
            # the session; a single flaky read timeout must not do that.
            if (
                result.http_error is not None
                or result.cancelled
                or result.error is not None
                or result.transport_error is not None
            ):
                _render_turn_error(result)
            elif not result.answer:
                typer.echo("(no answer)")
    finally:
        # C8: `/exit`, EOF, or an unhandled error all still free the
        # sandbox on the way out — but only for a session THIS invocation
        # created (`owned=True`, the fresh-session path). A resumed
        # session (`owned=False`) is left alone: it may still be wanted
        # for a later `agnes chat --session` resume, so leaving the REPL
        # must not delete it out from under the user. A killed process /
        # crashed terminal skips this `finally` entirely either way —
        # that IS the documented disconnect-≠-cancel gap; the reaper
        # reclaims an owned session later.
        if owned:
            _best_effort_delete_session(session_id)


@chat_app.command("_repl", hidden=True)
def _repl(
    slug: str | None = typer.Argument(
        None,
        help=(
            "Agent slug to chat with (see `agnes agent list`). Note: an agent "
            "literally named 'skills' is shadowed by `agnes chat skills`; use "
            "`agnes chat --agent <slug>` to address it unambiguously."
        ),
    ),
    once: str | None = typer.Option(
        None, "--once", help="Send a single prompt non-interactively and exit (scriptable)"
    ),
    as_json: bool = typer.Option(
        False, "--json", help="With --once, print the full AG-UI event list instead of just the answer text"
    ),
    session: str | None = typer.Option(
        None, "--session", help="Resume an existing session by id (see `agnes chat sessions`)."
    ),
    jsonl: bool = typer.Option(
        False,
        "--jsonl",
        help=(
            "Machine mode: JSON commands on stdin, JSON records on stdout, one per line. "
            "Commands sent before the session is up are backpressured, never rejected. "
            "For clients, not people; protocol reference: docs/cli-chat-jsonl.md."
        ),
    ),
    protocol: int | None = typer.Option(
        None,
        "--protocol",
        help="With --jsonl: the protocol major the client expects; a mismatch is refused before any network call.",
    ),
) -> None:
    """Interactive terminal chat with a composed agent, streamed live over
    the agent-as-API session endpoints.

    KNOWN LIMITATION (idle/paused sandbox): every `POST /messages` resets
    both the session's idle-activity clock and — if the sandbox had
    already paused between turns — its paused-sandbox clock (see
    `app.chat.manager.attach`/`_deliver_local_user_message`), so ordinary
    think-pauses between messages are safe and never 404 the next turn. A
    gap between messages longer than the server's `paused_ttl_seconds`
    (operator-configured, default 7 days) gets reaped in the background;
    the next message still works — a fresh sandbox spawns transparently —
    but loses any state (filesystem, running processes) the old one had.

    Disconnecting (Ctrl-\\, killing this process, a network drop) does NOT
    stop the run or refund budget — only `/cancel` does (which Ctrl-C
    triggers for you here). `/exit` best-effort deletes the session,
    freeing the sandbox immediately; a bare disconnect instead leaves it
    for the server's own idle/paused reaper to reclaim later. A resumed
    session (`--session`) is never deleted on exit — you did not open it.
    """
    if (slug is None) == (session is None):
        typer.echo("Error: give exactly one of an agent slug or --session <id>.", err=True)
        raise typer.Exit(2)
    if jsonl and (once is not None or as_json):
        typer.echo("Error: --jsonl cannot be combined with --once or --json.", err=True)
        raise typer.Exit(2)
    if protocol is not None and not jsonl:
        typer.echo("Error: --protocol only applies together with --jsonl.", err=True)
        raise typer.Exit(2)
    if as_json and once is None:
        typer.echo("Error: --json only applies together with --once.", err=True)
        raise typer.Exit(2)
    if session is not None and once is not None:
        typer.echo("Error: --once cannot be combined with --session.", err=True)
        raise typer.Exit(2)

    if jsonl:
        from cli.commands.chat_jsonl import (
            run_jsonl,  # local import: the module pulls in threading machinery the REPL never needs
        )

        raise typer.Exit(run_jsonl(slug=slug, session_id=session, expected_protocol=protocol))

    if session is not None:
        body, err = _resume_session(session)
        if err is not None:
            typer.echo(err[2], err=True)
            raise typer.Exit(1)
        assert body is not None
        _run_interactive(session, f"session {session}", owned=False, history=body["messages"])
        return

    assert slug is not None
    session_id, err = _open_session(slug)
    if err is not None:
        typer.echo(err[2], err=True)
        raise typer.Exit(1)
    assert session_id is not None

    if once is None:
        _run_interactive(session_id, slug, owned=True)
        return

    try:
        result = _send_turn(session_id, once, live_render=not as_json)
        if as_json:
            typer.echo(json.dumps(result.events, indent=2))
        else:
            typer.echo("")  # newline after streamed text (or nothing, if none arrived)

        exit_code = 0
        if result.http_error is not None:
            _render_turn_error(result)
            exit_code = 1
        elif result.cancelled:
            _render_turn_error(result)
            exit_code = 130
        elif result.transport_error is not None:
            # M2: --once still exits non-zero on a transport error (unlike
            # the interactive REPL, there's no next prompt to keep alive
            # for) — rendered only outside --json so it can't corrupt the
            # JSON dumped above.
            if not as_json:
                _render_turn_error(result)
            exit_code = 1
        elif result.error is not None:
            if not as_json:
                _render_turn_error(result)
            exit_code = 1
        elif not as_json and not result.answer:
            typer.echo("(no answer)")
    finally:
        _best_effort_delete_session(session_id)

    if exit_code:
        raise typer.Exit(exit_code)
