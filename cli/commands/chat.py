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
import shlex
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import typer
from typer.core import TyperGroup

from cli.api_paths import encode_segment
from cli.auth_errors import AuthError, emit
from cli.client import AgnesTransportError, ApiSseError, api_get, api_post, api_post_sse
from cli.client import api_delete as _sandbox_api_delete
from cli.error_render import render_error
from cli.query_hints import chat_session_not_found_hint
from cli.v2_client import V2ClientError, api_delete, api_get_json, api_get_stream, api_put_json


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


@chat_app.command("suggestions")
def chat_suggestions(
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim"),
) -> None:
    """What Agnes suggests you ask, for your own stack (spec §5.4).

    Backed by ``GET /api/chat/suggestions`` — the same server-side selection
    (``app.chat.suggestions.build_suggestions``) the web ``/chat`` empty
    state's "Suggested for you" row now fetches, so the desktop and web get
    identical starter prompts for the same caller.
    """
    try:
        body = api_get_json("/api/chat/suggestions")
    except (V2ClientError, AuthError) as exc:
        # Reuses the chat-route error unwrap (`_unwrap_chat_error`, defined
        # below) rather than a second copy: a failed fetch must read as a
        # failure, never as "zero suggestions" (see the empty-list branch
        # below, which is the ONLY path that prints "No suggested actions").
        _render_chat_error(exc, as_json=as_json)
        return
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    items = body.get("items", [])
    if not items:
        typer.echo("No suggested actions yet")
        return
    label_w = max(len(item.get("label", "")) for item in items)
    for item in items:
        desc = item.get("description") or ""
        typer.echo(f"  {item.get('label', ''):<{label_w}}  {desc}")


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

    resp = api_get(f"/api/chat/sessions/{encode_segment(chat_id)}/cost", params={"window": window})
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
        api_post(f"/api/v1/sessions/{encode_segment(session_id)}/cancel", timeout=10.0)
    except BaseException:
        pass


def _best_effort_delete_session(session_id: str) -> None:
    """C8: `/exit` (or falling off the end of `--once`) best-effort frees
    the sandbox via DELETE. A bare disconnect (killing this process,
    network drop) does NOT do this — the session is left for the server's
    own idle/paused reaper to reclaim on its own schedule."""
    try:
        _sandbox_api_delete(f"/api/v1/sessions/{encode_segment(session_id)}", timeout=10.0)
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
    resp = api_post(f"/api/v1/agents/{encode_segment(slug)}/sessions", json={})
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
    resp = api_get(f"/api/v1/sessions/{encode_segment(session_id)}")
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
        f"/api/v1/sessions/{encode_segment(session_id)}/messages",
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


# ---------------------------------------------------------------------------
# `agnes chat sessions ...` — conversation commands over the existing
# `/api/chat/sessions/{id}/…` routes (spec §5.3)
# ---------------------------------------------------------------------------


def _typed_error(code: str, message: str, *, as_json: bool, reason: str | None = None) -> None:
    """Print one typed CLI error and stop. Top-level `{"error", "message"}`
    under `--json` (plus `"reason"` when given), else the plain message —
    same shape `cli/commands/library.py::_render_typed_error` uses, for a
    client-generated error (no server round trip involved, e.g. the
    permanent-delete archive check below)."""
    if as_json:
        body: dict = {"error": code, "message": message}
        if reason:
            body["reason"] = reason
        typer.echo(json.dumps(body))
    else:
        typer.echo(message, err=True)
    raise typer.Exit(1)


def _unwrap_chat_error(exc: V2ClientError) -> tuple[str, str, str | None]:
    """(code, message, reason) from a server error on the chat session routes.

    Unlike the Library routes (`app/api/library.py`, always
    `HTTPException(status, detail={"error", "message"})`), the chat session
    routes predate that convention and answer inconsistently: some carry
    `detail={"error": ..., "message": ...}` (e.g. `session_archived` on
    pin), some carry `detail={"kind": ..., "hint": ...}` (e.g.
    `invalid_title` on rename), some carry a bare string `detail` (e.g.
    "file not found" on file download), and the ownership-gated routes
    (pin/rename/archive/delete/messages/files) answer a bare
    `HTTPException(404)` with NO body at all. This normalizes all four into
    one shape instead of surfacing "request_failed" for the common case.
    """
    raw = exc.body if isinstance(exc.body, dict) else {}
    detail = raw.get("detail")
    body = detail if isinstance(detail, dict) else {}
    if "error" in body:
        return body.get("error") or "request_failed", body.get("message") or str(exc), body.get("reason")
    if "kind" in body:
        return body.get("kind") or "request_failed", body.get("hint") or str(exc), None
    if exc.status_code == 404:
        message = detail if isinstance(detail, str) and detail else chat_session_not_found_hint()
        return "not_found", message, None
    if isinstance(detail, str) and detail:
        return "request_failed", detail, None
    return "request_failed", str(exc), None


def _render_chat_error(exc: V2ClientError | AuthError, *, as_json: bool) -> None:
    """Unwrap and print a server-raised chat error, then stop. Always raises
    `typer.Exit` — there is no return path.

    A 401 through `cli/v2_client.py` now arrives as `cli.auth_errors.
    AuthError` (`NotSignedIn` / `CredentialExpired`, spec §5.2/§5.8) rather
    than a plain `V2ClientError` — routed here through the SAME renderer
    (`cli.auth_errors.emit`) `agnes auth`/`agnes library` use, so the
    credential vocabulary cannot drift between the three surfaces."""
    if isinstance(exc, AuthError):
        emit(exc, as_json=as_json)
    code, message, reason = _unwrap_chat_error(exc)
    _typed_error(code, message, as_json=as_json, reason=reason)


def _mutate(as_json: bool, fn, summary) -> None:
    """Run one PUT/DELETE mutation against a chat session route, then print
    the result: raw JSON under `--json`, else `summary(body)`. `fn` and
    `summary` are thunks so every subcommand below reads as its one line of
    intent."""
    try:
        body = fn()
    except (V2ClientError, AuthError) as exc:
        _render_chat_error(exc, as_json=as_json)
        return
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
    else:
        typer.echo(summary(body))


sessions_app = typer.Typer(
    # Server-only is stated HERE, not only in the callback's docstring: a
    # Typer group renders this string as its help, so the docstring below
    # never reaches `agnes chat sessions --help` (command-UX playbook, the
    # one sanctioned `--scope` exemption: say it in the help text).
    help=(
        "Your conversations — list, or act on one via a subcommand (spec §5.3). "
        "Server-only: conversations are server app-state and are never mirrored "
        "locally by `agnes pull`, so there is no --scope to choose. Every run is "
        "server-side and says so (`source: server`)."
    ),
)
chat_app.add_typer(sessions_app, name="sessions")


def _paged_rows(body: object, key: str) -> tuple[list[dict], str | None]:
    """`(rows, next_cursor)` out of one paged-envelope response body,
    tolerating a legacy bare array from a server that predates this
    envelope (task-5-review Important 2): a caller pointed at an older
    server gets the FULL bare array back — every row, no `next_cursor` —
    which this returns as `(that array, None)` so a page-until-exhausted
    loop stops after one call instead of silently returning an empty
    result. `key` is `"sessions"` or `"messages"`."""
    if isinstance(body, list):
        return body, None
    if isinstance(body, dict):
        return body.get(key, []), body.get("next_cursor")
    return [], None


def _render_sessions_table(rows: list[dict]) -> None:
    if not rows:
        # Hint the next step rather than stopping at the fact (command-UX:
        # a "nothing found" must say what to do about it).
        typer.echo("No conversations yet. Start one with: agnes chat <slug>")
        return
    for row in rows:
        flags = "".join(
            [
                "P" if row.get("pinned") else " ",
                "A" if row.get("archived") else " ",
            ]
        )
        agent = row.get("agent_label") or "Default agent"
        typer.echo(
            f"{flags}  {row.get('id', ''):20s} {row.get('title') or '(untitled)':40.40s} "
            f"{agent:20.20s} msgs={row.get('message_count', 0)}"
        )


@sessions_app.callback(invoke_without_command=True)
def chat_sessions(
    ctx: typer.Context,
    archived: bool = typer.Option(False, "--archived", help="Only archived conversations"),
    all_: bool = typer.Option(False, "--all", help="Archived and live together"),
    limit: int | None = typer.Option(None, "--limit", help="Rows per page (server default when omitted)"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from a previous page's next_cursor"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Your conversations, pinned first then by last message.

    Server-only: a conversation lives in server app-state and is never
    mirrored locally by `agnes pull`, so there is nothing for a `--scope`
    to choose between — see the command-UX playbook's "Server-only reads"
    table (`.claude/skills/agnes-conventions/references/command-ux.md`).
    `--archived`/`--all` widen WHICH conversations are listed, never where
    they are read from.

    Bare `agnes chat sessions --json` keeps the historical bare-array shape
    (spec §8 backward compatibility) — nothing here changed for an existing
    caller that passes none of the flags below. Passing `--archived`,
    `--all`, `--limit` or `--cursor` opts into the paged envelope
    `{"sessions": [...], "next_cursor": ...}`.
    """
    if ctx.invoked_subcommand is not None:
        return
    params: dict = {}
    if archived:
        params["archived"] = True
    if all_:
        params["all"] = True
    if limit is not None:
        params["limit"] = limit
    if cursor:
        params["cursor"] = cursor
    try:
        body = api_get_json("/api/chat/sessions", **params)
    except (V2ClientError, AuthError) as exc:
        _render_chat_error(exc, as_json=as_json)
        return
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows, next_cursor = _paged_rows(body, "sessions")
    _render_sessions_table(rows)
    # Origin labelling, on every run: this command has no `--scope`, so the
    # one thing the reader cannot infer from the flags is where the rows came
    # from (command-UX playbook, "Server-only reads"). `--json` stdout stays
    # the verbatim body and carries no trailer.
    typer.echo("source: server")
    if next_cursor:
        # Carry the flags that defined this result set, not the cursor
        # alone (Devin Review on #2529): the cursor is an offset into the
        # exact list the first request computed, so `--cursor` without
        # `--archived`/`--all`/`--limit` applies page two's offset to the
        # DEFAULT (live-only) list and hands back the wrong rows.
        more = ["agnes", "chat", "sessions"]
        if archived:
            more.append("--archived")
        if all_:
            more.append("--all")
        if limit is not None:
            more += ["--limit", str(limit)]
        more += ["--cursor", shlex.quote(next_cursor)]
        typer.echo(f"\nMore: {' '.join(more)}", err=True)


@sessions_app.command("pin")
def chat_sessions_pin(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Pin a conversation to the top of your list."""
    _mutate(
        as_json,
        lambda: api_put_json(f"/api/chat/sessions/{encode_segment(chat_id)}/pin", {"pinned": True}),
        lambda body: f"Pinned {body.get('id', chat_id)}.",
    )


@sessions_app.command("unpin")
def chat_sessions_unpin(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Unpin a conversation."""
    _mutate(
        as_json,
        lambda: api_put_json(f"/api/chat/sessions/{encode_segment(chat_id)}/pin", {"pinned": False}),
        lambda body: f"Unpinned {body.get('id', chat_id)}.",
    )


@sessions_app.command("rename")
def chat_sessions_rename(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    title: str = typer.Argument(..., help="New title"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Rename a conversation."""
    _mutate(
        as_json,
        lambda: api_put_json(f"/api/chat/sessions/{encode_segment(chat_id)}/title", {"title": title}),
        lambda body: f'Renamed {chat_id} to "{body.get("title", title)}".',
    )


@sessions_app.command("archive")
def chat_sessions_archive(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Archive a conversation — it leaves your list; nothing is deleted."""
    _mutate(
        as_json,
        lambda: api_put_json(f"/api/chat/sessions/{encode_segment(chat_id)}/archived", {"archived": True}),
        lambda body: f"Archived {body.get('id', chat_id)}.",
    )


@sessions_app.command("unarchive")
def chat_sessions_unarchive(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Restore an archived conversation."""
    _mutate(
        as_json,
        lambda: api_put_json(f"/api/chat/sessions/{encode_segment(chat_id)}/archived", {"archived": False}),
        lambda body: f"Restored {body.get('id', chat_id)}.",
    )


#: Page size for `_find_session_row`'s exhaustive lookup (spec §5.3's "only
#: for archived conversations" rule on `--permanent`). There is no
#: single-session read route on this router (only listing, messages and
#: files — `GET /api/v1/sessions/{id}` is a different, agent-scoped router
#: that 404s whenever `agent_id is None` and is not a substitute), so this
#: pages the FULL `all=true` listing rather than stopping at one page
#: (task-5-review Important 3): a session that sorts past row 200 must
#: still be found, not conservatively reported as missing.
_SESSION_LOOKUP_PAGE_SIZE = 200


def _find_session_row(chat_id: str) -> dict | None:
    """The row for `chat_id`, paging the caller's full (`all=true`) session
    list to exhaustion — see the page-size comment above for why this pages
    rather than reading one page. Tolerates a legacy bare-array response
    (`_paged_rows`): that shape already carries every row with nothing left
    to page through."""
    cursor: str | None = None
    while True:
        params: dict = {"all": True, "limit": _SESSION_LOOKUP_PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        body = api_get_json("/api/chat/sessions", **params)
        rows, cursor = _paged_rows(body, "sessions")
        match = next((row for row in rows if row.get("id") == chat_id), None)
        if match is not None:
            return match
        if not cursor:
            return None


@sessions_app.command("delete")
def chat_sessions_delete(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    permanent: bool = typer.Option(
        False, "--permanent", help="Delete for good (archived conversations only) — cannot be undone"
    ),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Delete a conversation.

    Without `--permanent` this is the web's soft delete: the conversation is
    archived (`DELETE /api/chat/sessions/{id}`), reversible with `agnes chat
    sessions unarchive`. `--permanent` is the web's "Delete permanently" —
    only for a conversation that is ALREADY archived, and irreversible, so
    it asks for confirmation outside `--json` (skip with `--yes`).
    """
    if permanent:
        try:
            row = _find_session_row(chat_id)
        except (V2ClientError, AuthError) as exc:
            _render_chat_error(exc, as_json=as_json)
            return
        if row is None:
            _typed_error("not_found", chat_session_not_found_hint(), as_json=as_json)
            return
        if not row.get("archived"):
            _typed_error(
                "not_archived",
                f"Archive this conversation before deleting it permanently: agnes chat sessions archive {chat_id}",
                as_json=as_json,
            )
            return
        if not as_json and not yes:
            typer.confirm(
                f"Permanently delete conversation {chat_id}? This cannot be undone.",
                abort=True,
            )
        path = f"/api/chat/sessions/{encode_segment(chat_id)}/permanent"
        # `require_archived=true` is what actually enforces the rule: the
        # precheck above is only for the early, friendly message (and to
        # decide whether to prompt at all). Between that listing and this
        # request the conversation can be unarchived from another client,
        # and only the server can refuse on the state it sees at delete
        # time — it answers a typed `409 not_archived`, rendered by
        # `_render_chat_error` like every other typed refusal.
        params = {"require_archived": "true"}
    else:
        path = f"/api/chat/sessions/{encode_segment(chat_id)}"
        params = {}
    try:
        body = api_delete(path, **params)
    except (V2ClientError, AuthError) as exc:
        _render_chat_error(exc, as_json=as_json)
        return
    if as_json:
        typer.echo(json.dumps(body or {"id": chat_id, "deleted": True, "permanent": permanent}, indent=2, default=str))
    else:
        typer.echo(f"Permanently deleted {chat_id}." if permanent else f"Archived {chat_id}.")


# ---------------------------------------------------------------------------
# `agnes chat sessions files ...` — the Files drawer (spec §5.3)
# ---------------------------------------------------------------------------


class _FilesGroup(TyperGroup):
    """Redirect a bare conversation id (not the literal "download") to
    `_list`. Mirrors `_ChatGroup`'s trick above for the identical shape
    clash: `agnes chat sessions files <id>` must list, but `download` is
    also a real subcommand, and Click cannot resolve a Group that has both
    an argument-taking callback and a named subcommand without one
    shadowing the other."""

    def parse_args(self, ctx: typer.Context, args: list[str]) -> list[str]:
        if args and args[0] not in self.commands and not args[0].startswith("-"):
            args = ["_list", *args]
        return super().parse_args(ctx, args)


files_app = typer.Typer(cls=_FilesGroup, help="Files in a conversation's workspace (uploaded and generated).")
sessions_app.add_typer(files_app, name="files")


@files_app.command("_list", hidden=True)
def chat_sessions_files_list(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Files in this conversation's workspace — the web's Files drawer."""
    try:
        body = api_get_json(f"/api/chat/sessions/{encode_segment(chat_id)}/files")
    except (V2ClientError, AuthError) as exc:
        _render_chat_error(exc, as_json=as_json)
        return
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    files = body.get("files", [])
    if not files:
        typer.echo("No files.")
        return
    for f in files:
        typer.echo(f"{f.get('path', ''):55.55s} {f.get('size_bytes', 0):>12,} bytes")
    if body.get("truncated"):
        typer.echo("\n(listing truncated — not every file is shown)", err=True)


@files_app.command("download")
def chat_sessions_files_download(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    file_id: str = typer.Argument(..., help="File path, from `agnes chat sessions files <id>`"),
    to: Path | None = typer.Option(
        None, "--to", help="Local path to save to (default: the file's own name in the current directory)"
    ),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing local file"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Download one file from a conversation's workspace, straight to disk —
    never through a capped in-memory buffer (`api_get_stream`)."""
    dest = to if to is not None else Path(PurePosixPath(file_id).name)
    if dest.exists() and not force:
        _typed_error(
            "file_exists",
            f"'{dest}' already exists. Use --force to overwrite or --to to pick another path.",
            as_json=as_json,
        )
        return
    try:
        written = api_get_stream(
            f"/api/chat/sessions/{encode_segment(chat_id)}/files/download", str(dest), path=file_id
        )
    except (V2ClientError, AuthError) as exc:
        _render_chat_error(exc, as_json=as_json)
        return
    if as_json:
        typer.echo(json.dumps({"path": str(dest), "size_bytes": written}, indent=2))
    else:
        typer.echo(f"Downloaded {written:,} bytes to {dest}")


# ---------------------------------------------------------------------------
# `agnes chat transcript <id>` — the web's Copy transcript (spec §5.3, §3.2)
# ---------------------------------------------------------------------------

# Twin of chat.js's `_TOOL_LABELS` (`fetchTranscriptMarkdown`'s tool-call
# rendering) — one human head per raw tool id, so the CLI's plain-text
# export reads the same as the web's clipboard copy instead of drifting the
# moment either side adds a tool.
_TOOL_LABELS: dict[str, str] = {
    "Bash": "Running a command",
    "Read": "Reading a file",
    "Write": "Writing a file",
    "Edit": "Editing a file",
    "Glob": "Listing files",
    "Grep": "Searching files",
    # Both names of the SDK's subagent-dispatch tool: `Task` is what the engine
    # puts in the SDK's tool list, `Agent` what the model emits when it calls it.
    "Task": "Delegating to a subagent",
    "Agent": "Delegating to a subagent",
    "WebSearch": "Searching the web",
    "WebFetch": "Fetching a page",
    "TodoWrite": "Planning steps",
    "fact_search": "Searched the knowledge graph",
    "fact_neighbors": "Walked related facts",
    "fact_edges": "Listed relationships",
    "fact_claims": "Read the evidence",
    "delegate_to_agent": "Delegating to another agent",
}

# Twin of chat.js's `_BASH_COMMAND_LABELS` — order matters, first prefix
# match wins.
_BASH_COMMAND_LABELS: list[tuple[str, str]] = [
    ("agnes catalog", "Reading the data catalog"),
    ("agnes schema", "Reading a table schema"),
    ("agnes describe", "Sampling table rows"),
    ("agnes query", "Querying data"),
    ("agnes snapshot", "Snapshotting remote data"),
    ("agnes stack", "Browsing data packages"),
    ("agnes pull", "Syncing data"),
    ("python", "Running Python"),
]

_MCP_TOOL_RE = re.compile(r"^mcp__.+?__(.+)$")


def _plain_tool_name(tool: str) -> str:
    """`mcp__<server>__<tool>` -> `<tool>`; anything else unchanged. Twin of
    chat.js's `_plainToolName`."""
    m = _MCP_TOOL_RE.match(tool or "")
    return m.group(1) if m else (tool or "")


def _tool_label(tool: str, args: dict | None) -> str:
    """Twin of chat.js's `_toolLabel`."""
    bare = _plain_tool_name(tool)
    if bare == "Bash":
        cmd = (args or {}).get("command")
        cmd = cmd.strip() if isinstance(cmd, str) else ""
        for prefix, label in _BASH_COMMAND_LABELS:
            if cmd.startswith(prefix):
                return label
        return _TOOL_LABELS["Bash"]
    if bare in _TOOL_LABELS:
        return _TOOL_LABELS[bare]
    words = re.sub(r"[_-]+", " ", bare).strip()
    if not words:
        return "tool"
    return words[0].upper() + words[1:]


def _format_tool_call(tc: dict) -> tuple[str, str, str] | None:
    """(label, tool, args_json) for one `tool_calls[]` entry, or `None` for
    a row with no `tool` name — the shape of the chat manager's
    cancelled/interrupted markers (`{"cancelled": true}`,
    `{"interrupted": true, "reason": ...}`), which are the only
    `tool_calls` a persisted message ever actually carries otherwise. Twin
    of chat.js's `formatToolCall`."""
    tool = tc.get("tool") if isinstance(tc, dict) else None
    if not isinstance(tool, str):
        return None
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    return _tool_label(tool, args), tool, json.dumps(args, indent=2)


_TRANSCRIPT_ROLE_LABELS = {"user": "You", "assistant": "Agnes"}


#: The web's own fallback for a session with no title (`app/web/router.py`,
#: `chat.js`'s `wireCopyTranscript`) — `chat_transcript` uses the same
#: string so a title-less conversation's export reads identically either
#: side.
UNTITLED_CHAT_LABEL = "Untitled chat"


def render_transcript(
    messages: list[dict],
    *,
    title: str | None = None,
    chat_id: str | None = None,
    exported_at: str | None = None,
) -> str:
    r"""The thread as markdown, in the web's Copy-transcript layout
    (`fetchTranscriptMarkdown` in chat.js).

    §3.2 makes this function the single owner of the layout the desktop's
    Copy transcript button also copies — so the header chat.js prepends
    (`# {title}`, blank, `Session: \`{id}\``, `Exported: {iso}`, blank) is
    reproduced here too (task-5-review F6/ruling), not just the per-message
    body: a renderer that only matched the messages would still produce two
    different documents under the one name "Copy transcript".

    The header is keyword-only and OMITTED when neither `title` nor
    `chat_id` is given — `render_transcript(messages)` alone stays exactly
    the pinned `(messages: list[dict]) -> str` interface, message-body-only,
    for a caller that only has a message list (there is no session lookup
    to fabricate a title from). `chat_transcript` below always supplies all
    three, `exported_at` pre-formatted by the caller so this function stays
    a pure string transform (and so a golden fixture can pin a fixed
    timestamp instead of `datetime.now()`).
    """
    out: list[str] = []
    if title is not None or chat_id is not None:
        if title is not None:
            out.append(f"# {title}")
            out.append("")
        if chat_id is not None:
            out.append(f"Session: `{chat_id}`")
        if exported_at is not None:
            out.append(f"Exported: {exported_at}")
        out.append("")
    for msg in messages:
        role = msg.get("role", "")
        who = _TRANSCRIPT_ROLE_LABELS.get(role, role)
        content = _strip_next_actions((msg.get("content") or "").strip())
        out.append(f"## {who} · {msg.get('created_at', '')}")
        out.append("")
        out.append(content)
        out.append("")
        for tc in msg.get("tool_calls") or []:
            call = _format_tool_call(tc)
            if call is None:
                continue
            label, tool, args_json = call
            out.append(f"<details><summary>tool: {label} ({tool})</summary>")
            out.append("")
            out.append("```json")
            out.append(args_json)
            out.append("```")
            out.append("")
            out.append("</details>")
            out.append("")
    return "\n".join(out).rstrip() + "\n"


#: Page size `agnes chat transcript` requests per `GET .../messages` call.
#: Deliberately its own literal rather than the server's
#: `MESSAGES_DEFAULT_PAGE_SIZE` (`app/api/chat.py`) — the CLI never mirrors
#: a server default as its own constant (same rule `cli/commands/
#: library.py` follows), it just always asks for one explicitly.
_TRANSCRIPT_PAGE_SIZE = 200


@chat_app.command("transcript")
def chat_transcript(
    chat_id: str = typer.Argument(..., help="Conversation id (see `agnes chat sessions`)"),
    as_json: bool = typer.Option(False, "--json", help="Emit the raw message list instead of markdown"),
) -> None:
    """The whole thread, in the web's Copy transcript markdown layout.

    Pages `GET /api/chat/sessions/{id}/messages` until the server reports no
    more (`next_cursor: null`) — never capped at one page, unlike a single
    reload's in-memory fetch. Tolerates an older server that doesn't know
    the `limit`/`cursor` params yet (`_paged_rows`): it answers the bare,
    already-complete array, so the loop takes that as the whole transcript
    rather than reading it as "empty, keep paging" and printing nothing
    (task-5-review Important 2).

    `--json` emits `{"messages": [...]}` only — no title, no header — so it
    never pages the session list to resolve one (task-13 brief parked item):
    `_find_session_row`'s exhaustive lookup is real network work (up to
    `_SESSION_LOOKUP_PAGE_SIZE`-row pages until a match or exhaustion) spent
    purely on a field the JSON body doesn't carry.
    """
    title = UNTITLED_CHAT_LABEL
    if not as_json:
        try:
            session_row = _find_session_row(chat_id)
        except (V2ClientError, AuthError) as exc:
            _render_chat_error(exc, as_json=as_json)
            return
        # `.strip()` matches the web's own fallback (`app/web/router.py`:
        # `(s.title or "").strip() or "Untitled chat"`) — a whitespace-only
        # title (blank rename, a stray space) renders as "Untitled chat" on
        # both surfaces instead of an empty-looking `# ` heading here.
        title = ((session_row or {}).get("title") or "").strip() or UNTITLED_CHAT_LABEL

    messages: list[dict] = []
    cursor: str | None = None
    while True:
        params: dict = {"limit": _TRANSCRIPT_PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        try:
            body = api_get_json(f"/api/chat/sessions/{encode_segment(chat_id)}/messages", **params)
        except (V2ClientError, AuthError) as exc:
            _render_chat_error(exc, as_json=as_json)
            return
        page, cursor = _paged_rows(body, "messages")
        messages.extend(page)
        if not cursor:
            break
    if as_json:
        typer.echo(json.dumps({"messages": messages}, indent=2, default=str))
        return
    exported_at = datetime.now(UTC).isoformat()
    typer.echo(render_transcript(messages, title=title, chat_id=chat_id, exported_at=exported_at), nl=False)
