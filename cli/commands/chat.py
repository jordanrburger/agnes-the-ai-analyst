"""`agnes chat` — CLI surface for chat.

Independent things live under one `chat` verb:

  - `agnes chat skills [--json]` — mirrors `GET /api/chat/skills`, the
    server-normalized skills + commands catalog that backs the web chat
    composer's slash menu (see `app/chat/skills_catalog.py`).
  - `agnes chat upload <file> --chat-id <id> [--kind data|image|document]
      [--as-table NAME] [--json]` — upload a local file into your chat
    workspace via `POST /api/chat/uploads`. Visible only in `--chat-id`
    (TEAG-212) — there is no "next session" pool to fall back on anymore.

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

import html
import json
import queue
import re
import shlex
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

import httpx
import typer
from typer.core import TyperGroup

from cli.api_paths import encode_segment
from cli.auth_errors import AuthError, emit
from cli.chat_cost_format import format_chat_cost
from cli.client import AgnesTransportError, ApiSseError, api_get, api_post, api_post_sse
from cli.client import api_delete as _sandbox_api_delete
from cli.commands.agent import resolve_agent_ref
from cli.config import conversation_link
from cli.error_render import (
    AGENT_NOT_FOUND_ACCESS_HINT,
    agent_not_found_access_hint,
    refusal_sentence,
    render_error,
    render_response_error,
    validation_errors_text,
)
from cli.lib.numbers import FiniteFloat
from cli.lib.terminal_text import terminal_plain
from cli.lib.upload_name import safe_upload_name
from cli.query_hints import chat_session_not_found_hint
from cli.session_handoff import announce_session
from cli.view_text import view_markdown
from cli.v2_client import (
    V2ClientError,
    api_delete,
    api_get_json,
    api_get_stream,
    api_patch_json,
    api_post_json,
    api_put_json,
)
from src.transcript_parts import fixed_interruption_notice as _fixed_interruption_notice

try:
    # Importing the module is what engages GNU readline (or libedit's
    # emulation of it) for every subsequent call to the builtin `input()` —
    # history, arrow-key recall, Ctrl-A/E/W. Not present in a stock Windows
    # Python (no `pyreadline`/`pyreadline3` installed); `_LineSource` below
    # degrades to a plain blocking read in that case; see final review
    # Important 5.
    import readline as _readline  # noqa: F401
except ImportError:  # pragma: no cover - platform-dependent
    pass

try:
    # POSIX only (not present on a stock Windows Python) — used by
    # `_LineSource` to restore the tty's mode on `close()`; see final
    # re-review NEW-A.
    import termios as _termios
except ImportError:  # pragma: no cover - platform-dependent
    _termios = None  # type: ignore[assignment]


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
        if (
            not args
            or args[0].split("=", 1)[0] in _CHIEF_OF_STAFF_OPTIONS
            or (args[0] not in self.commands and not args[0].startswith("-"))
        ):
            args = ["_repl", *args]
        return super().parse_args(ctx, args)


_CHIEF_OF_STAFF_OPTIONS = frozenset({"--once", "--json", "--jsonl", "--protocol", "--new"})


_SECTION_WORKSPACE = "Skills & files"
_SECTION_ANSWERS = "Running answers"
_SECTION_CONVERSATIONS = "Conversations"
_SECTION_ADMIN_CHANGES = "Admin changes"

chat_app = typer.Typer(
    cls=_ChatGroup,
    help="Streaming terminal chat with a composed agent, plus the skills/commands catalog.",
    epilog=(
        'Usage: agnes chat [<slug>] [--once "<prompt>" [--json]]\n\n'
        "Without <slug>, agnes chat talks to your Default agent, the agent that "
        "works for you.\n\n"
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
        "Where the instance has agent conversations on, agnes chat <slug> resumes "
        "your main conversation with that agent; --new opens a fresh session "
        "instead.\n\n"
        "agnes chat --session <id> resumes an existing session instead of "
        'opening a new one; with --once "<prompt>" it sends that one message '
        "to the session and exits, keeping the session. agnes chat sessions "
        "lists your conversations.\n\n"
        "Piped stdin (not a terminal) is sent as ONE message, then the command "
        "exits: printf 'line one\\nline two' | agnes chat --session <id>\n\n"
        "--jsonl is the machine mode for scripts and other clients: JSON "
        "commands on stdin, JSON records on stdout, one per line, e.g. "
        'echo \'{"op": "send", "op_id": "1", "input": "hi"}\' | agnes chat --session <id> --jsonl. '
        "Protocol reference: docs/cli-chat-jsonl.md."
    ),
)


def _fail(resp) -> None:
    typer.echo(render_response_error(resp), err=True)
    raise typer.Exit(1)


@chat_app.command("skills", rich_help_panel=_SECTION_WORKSPACE)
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


@chat_app.command("suggestions", rich_help_panel=_SECTION_WORKSPACE)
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


@chat_app.command("cost", rich_help_panel=_SECTION_ANSWERS)
def chat_cost(
    chat_id: str = typer.Argument(..., help="Conversation id, e.g. from the /chats page URL."),
    window: str = typer.Option("all", "--window", help="1d|7d|30d|all — default is the whole conversation."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """What one of YOUR OWN conversations has cost so far (TEAG-28).

    Mirrors ``GET /api/chat/sessions/<chat_id>/cost`` — the self-service
    counterpart of the admin-only ``agnes admin telemetry chat-cost``, scoped to
    one conversation you own. 404 if the conversation isn't yours (or
    doesn't exist); 501 if this instance's app-state backend is still
    DuckDB, since the prompt-cache figures behind this measurement are
    Postgres-only.

    Priced by the model each turn actually ran on, cached vs uncached reads
    reported separately (a cached prefix re-read costs a fraction of the
    same volume of fresh input) — see `agnes admin telemetry chat-cost --help`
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
        f"  total: {format_chat_cost(t)}   "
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
                f"{format_chat_cost(row, table=True)}  {row.get('cache_accounting', '?')}"
            )

    for note in data.get("notes") or []:
        typer.echo("")
        typer.echo(f"  note: {note}")


_STOP_EXEC_STATES = ("reserved", "delivered", "ambiguous")
_STOP_MAX_TURNS = 8


@chat_app.command("stop", rich_help_panel=_SECTION_ANSWERS)
def chat_stop(
    chat_id: str = typer.Argument(..., help="Conversation id, e.g. from the /chats page URL."),
    turn: list[str] = typer.Option(
        [], "--turn", help="Turn id to stop; repeat for several. Default: every turn running or queued now."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Ask the server to stop the running answer of one of YOUR conversations.

    Mirrors ``POST /api/chat/sessions/<chat_id>/turns/cancel``. Works without
    a live socket. A turn reports ``requested`` until the server has proof its
    execution is over, and only then ``stopped`` — run the command again, or
    watch the page, to see the confirmation. 404 if the conversation isn't
    yours (or doesn't exist).
    """
    base = f"/api/chat/sessions/{encode_segment(chat_id)}"
    turn_ids = list(dict.fromkeys(turn))
    if len(turn_ids) > _STOP_MAX_TURNS:
        typer.echo(f"Error: at most {_STOP_MAX_TURNS} --turn ids per request, got {len(turn_ids)}.", err=True)
        raise typer.Exit(2)
    if not turn_ids:
        status = api_get(f"{base}/status")
        if status.status_code == 404:
            typer.echo(f"Error (404): {chat_session_not_found_hint()}", err=True)
            raise typer.Exit(1)
        if status.status_code != 200:
            _fail(status)
        body = status.json()
        turn_ids = [t["turn_id"] for t in (body.get("turns") or []) if t.get("exec_state") in _STOP_EXEC_STATES]
        if not turn_ids and not body.get("durable") and body.get("state") in ("running", "possibly_running"):
            typer.echo(
                "Error: this instance does not track turns (durable chat turns are off), so the CLI cannot stop "
                "this answer. Stop it from the web page.",
                err=True,
            )
            raise typer.Exit(1)
        if not turn_ids:
            for item in status.json().get("turns") or []:
                if item.get("stop") == "unconfirmed":
                    typer.echo(f"  {item.get('turn_id')}: Stop not confirmed - the answer may still be running")
            typer.echo("Nothing is running in this conversation.")
            return
    data: dict = {"turns": []}
    for start in range(0, len(turn_ids), _STOP_MAX_TURNS):
        resp = api_post(f"{base}/turns/cancel", json={"turn_ids": turn_ids[start : start + _STOP_MAX_TURNS]})
        if resp.status_code == 404:
            typer.echo(f"Error (404): {chat_session_not_found_hint()}", err=True)
            raise typer.Exit(1)
        if resp.status_code not in (200, 202):
            _fail(resp)
        part = resp.json()
        data = {**part, "turns": [*data["turns"], *(part.get("turns") or [])]}
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    for item in data.get("turns") or []:
        label = "Stop not confirmed" if item.get("state") == "unconfirmed" else item.get("state")
        typer.echo(f"  {item.get('turn_id')}: {label}")
    if any(item.get("state") == "requested" for item in data.get("turns") or []):
        typer.echo("Stop requested — not confirmed until the server has proof the answer has ended.")


@chat_app.command("upload", rich_help_panel=_SECTION_WORKSPACE)
def chat_upload(
    file: Path = typer.Argument(..., help="Local file to upload into your chat workspace."),
    chat_id: str = typer.Option(
        ...,
        "--chat-id",
        help="Conversation id, e.g. from the /chats page URL. The upload is only visible in "
        "this conversation (TEAG-212) — reuse it in another one with the composer's "
        "'Previous upload' picker or POST /api/chat/uploads/{upload_id}/attach.",
    ),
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
    available to Claude in the ``--chat-id`` conversation's next sandbox
    session — and only there (see ``--chat-id``'s help).

    For data files (CSV, parquet, XLSX) pass ``--as-table NAME`` to register
    the file as a workspace-local queryable table so ``agnes query`` can reach
    it in-session without an admin table-registry entry.

    Examples::

        agnes chat upload data.csv --chat-id <id> --kind data --as-table my_data
        agnes chat upload report.pdf --chat-id <id> --kind document
        agnes chat upload chart.png --chat-id <id> --kind image --json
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

    data: dict[str, str] = {"kind": kind, "chat_id": chat_id}
    if as_table is not None:
        data["register_as_table"] = "true"
        data["table_name"] = as_table

    with file.open("rb") as fh:
        resp = api_post(
            "/api/chat/uploads",
            files={"file": (safe_upload_name(file.name), fh, _guess_content_type(file))},
            data=data,
        )

    if resp.status_code != 200:
        _fail(resp)

    body = resp.json()
    table_missing = as_table is not None and not body.get("table_name")
    if as_json:
        typer.echo(json.dumps(body, indent=2))
    else:
        typer.echo(f"Uploaded: {body.get('filename')}  ({body.get('size_bytes', 0):,} bytes)")
        if body.get("table_name"):
            typer.echo(f"  Registered as table: {body['table_name']}")
        typer.echo(f"  Workspace path: {body.get('workspace_path')}")
        hint = body.get("hint")
        if hint:
            typer.echo(f"  Hint: {hint}")
        warning = body.get("delivery_warning")
        if warning:
            typer.echo(f"  Warning: {warning}")
    if table_missing:
        reason = body.get("registration_error") or "the server did not register it"
        typer.echo(f"The file was uploaded, but table '{as_table}' was not registered: {reason}", err=True)
        raise typer.Exit(1)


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
_NEXT_ACTIONS_OPEN_RE = re.compile(r"```(next_actions|run_report|agnes-view)[ \t]*\r?\n", re.IGNORECASE)
_NEXT_ACTIONS_CLOSE = "```"
_NEXT_ACTIONS_CLOSE_RE = re.compile(r"^```[ \t]*\r?$", re.MULTILINE)


def _close_at(text: str, start: int) -> int:
    found = _NEXT_ACTIONS_CLOSE_RE.search(text, start)
    return found.start() if found else -1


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


def _block_text(match: re.Match[str], body: str) -> str:
    if match.group(1).lower() != "agnes-view":
        return ""
    return view_markdown(body.rstrip("\r\n"), charts=False)


def _strip_next_actions(text: str) -> str:
    out = text
    start = 0
    while True:
        m = _NEXT_ACTIONS_OPEN_RE.search(out, start)
        if not m:
            return out.rstrip()
        close = _close_at(out, m.end())
        if close == -1:
            return out.rstrip()
        replacement = _block_text(m, out[m.end() : close])
        out = out[: m.start()] + replacement + out[close + len(_NEXT_ACTIONS_CLOSE) :]
        start = m.start() + len(replacement)


def _is_opener_prefix(s: str) -> bool:
    """Could ``s`` still be the START of a ```next_actions opener once more
    characters arrive? (``s`` begins at a backtick; a newline would already
    have completed the opener and matched the regex instead.)"""
    sl = s.lower()
    for head in ("```next_actions", "```run_report", "```agnes-view"):
        if len(sl) <= len(head):
            if head.startswith(sl):
                return True
        elif sl.startswith(head) and re.fullmatch(r"[ \t]*\r?", sl[len(head) :]) is not None:
            return True
    return False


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
                close = _close_at(buf, m.end())
                if close != -1:
                    # Complete trailer: release what precedes it, drop the
                    # block, keep scanning (another block may follow).
                    out.append(buf[: m.start()])
                    out.append(_block_text(m, buf[m.end() : close]))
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


class _LineSource:
    """The ONE thread allowed to read stdin for the whole REPL.

    Two consumers want a line: the prompt loop, and a card's input owner
    running while `_send_turn` keeps draining the SSE stream. Both calling
    `input()` would race for the same descriptor, and — worse — an owner
    abandoned at its deadline or by a resolution would still be parked inside
    `input()` and would swallow the user's NEXT REPL command. One reader
    publishes lines onto an internal FIFO and whoever is currently entitled
    to a line takes it; an abandoned owner simply stops taking (spec
    Decision 12).

    Backed by an owned `collections.deque` + `threading.Condition` rather
    than `queue.Queue` (review round 1, finding 5): a card-open drain (see
    `_drain_pending_lines`) needs to inspect the head without removing it,
    which `queue.Queue` has no public API for — reaching into its private
    `mutex`/`queue`/`unfinished_tasks` attributes to fake one is exactly the
    unversioned-internals dependency this avoids.

    The single reader thread reads the real terminal through the builtin
    `input()` (final review Important 5), not a bare `stream.readline()`:
    `input()` is what engages GNU readline (history, arrow-key recall,
    Ctrl-A/E/W) when the `readline` module has been imported, which this
    module does at import time on platforms that have it. This is safe with
    exactly one thread ever calling `input()` — the property this class
    exists to guarantee — and works precisely because `input()` prints
    nothing itself here: every visible prompt (the bare "> ", a card's own
    rendered text) is written by whichever consumer is about to call
    `read()`/`read_for_owner()`, same as before, so the reader thread
    calling `input()` underneath never double-prints a prompt. An injected
    `stream` (tests) keeps using `stream.readline()` — `input()` always
    reads real `sys.stdin` regardless of any argument, so it cannot be
    driven by a fake stream.

    `stream` is injectable so tests drive it without a tty.
    """

    def __init__(self, stream: Any = None) -> None:
        self._stream = stream if stream is not None else sys.stdin
        self._cond = threading.Condition()
        self._lines: deque[str | None] = deque()
        # GNU readline (engaged by `input()` in `_run` below, final review
        # Important 5) puts the tty into raw mode (ECHO/ICANON off) for as
        # long as the reader thread is parked inside it — which, since this
        # thread is a daemon that `close()` never joins, is effectively the
        # whole process lifetime. `readline` itself restores the terminal
        # (`rl_deprep_terminal`) only when ITS OWN call returns; an abandoned
        # `input()` at process exit never gets that chance, so the terminal
        # is left raw for the user's shell after `/exit` (final re-review
        # NEW-A — reproduced under a real pty). Saved here, restored in
        # `close()`, best-effort and tty-only.
        self._saved_termios_attrs: list[Any] | None = None
        if _termios is not None:
            try:
                if self._stream.isatty():
                    self._saved_termios_attrs = _termios.tcgetattr(self._stream)
            except (OSError, ValueError, AttributeError, TypeError):
                # TypeError: a `stream` that answers `isatty()` but has no
                # `fileno()` (or an unusual one) — an injected fake in tests,
                # never a real `sys.stdin`. Best-effort either way: no saved
                # attrs just means `close()` skips the restore below.
                self._saved_termios_attrs = None
        # Lines a card-open drain rejected, or a retiring `_CardOwner` gave
        # back (see `_drain_pending_lines` / `reserve_for_others`): visible
        # to `read()`/`peek_nowait`/`take_nowait` (the REPL prompt, or a
        # LATER card's own drain), but never to `read_for_owner` — the
        # CURRENT card's `_CardOwner` must not be able to re-grab the exact
        # line its own drain just decided was not meant for it (review round
        # 1, findings 1 and 2: without this split, a background owner
        # starting right after the drain can win the race for that same line
        # before a matching `*_RESOLVED` retires it).
        #
        # A FIFO, not a single slot (Devin review, "Card cleanup erases
        # queued input"): a drain-rejected line and a line an owner gives
        # back on retirement can be in flight at the same moment, and a
        # single slot silently DROPPED the older of the two — the user's
        # queued REPL command vanished with no trace. Reserved lines are
        # always older than anything still in `_lines` (each was taken off
        # its head), so serving this deque first, in order, is the original
        # typing order.
        self._reserved: deque[str | None] = deque()
        self._eof = False
        self._closed = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="agnes-chat-stdin")
        self._thread.start()

    def _run(self) -> None:
        use_input = self._stream is sys.stdin
        while True:
            eof = False
            try:
                if use_input:
                    # `input()` already strips the trailing newline, so a
                    # genuinely blank user line comes back as `""` —
                    # INDISTINGUISHABLE from `readline()`'s own EOF sentinel
                    # (an empty string with no newline at all) if compared
                    # the same way. `eof` is tracked explicitly instead of
                    # inferred from `line == ""` so a blank `Enter` press
                    # is never misread as end-of-input.
                    try:
                        line = input()
                    except EOFError:
                        line, eof = "", True
                else:
                    line = self._stream.readline()
                    eof = line == ""
            except (OSError, ValueError):
                line, eof = "", True
            except KeyboardInterrupt:
                # Ctrl-C while this background thread happens to be inside
                # the readline-backed input() call. SIGINT delivery and the
                # resulting KeyboardInterrupt are ordinarily a main-thread
                # concern in CPython (the bare prompt's own `except
                # KeyboardInterrupt` in `_run_interactive` is what actually
                # handles the user-visible case) — this is defensive only,
                # so this thread keeps reading rather than treating the
                # interrupt as EOF.
                continue
            with self._cond:
                if self._closed:
                    return
                self._lines.append(None if eof else line.rstrip("\n"))
                self._cond.notify_all()
                if eof:
                    return

    def _take_reserved_or_none(self) -> tuple[bool, str | None]:
        """Must be called with `self._cond` held. Pops the reserved line, if
        any, else reports none available."""
        if self._reserved:
            return True, self._reserved.popleft()
        return False, None

    def read(self, timeout: float | None = None) -> str | None:
        """One line, or `None` at EOF (sticky). Raises `queue.Empty` on timeout.

        The ordinary read path: the REPL prompt, and a card-open drain's
        `peek_nowait`/`take_nowait` below. Sees a reserved line (see
        `reserve_for_others`) before anything newer — `read_for_owner` is
        the one path that does not.

        The reserved-line check happens BEFORE the sticky-EOF check (review
        round 2, new defect B): `_eof` can already be true from a DIFFERENT
        read path (e.g. `read_for_owner` consuming the real stdin EOF while
        a card's own drain-rejected line is still sitting in reserve) —
        without this order that reserved line would be silently unreachable
        forever, exactly the "line vanishes with no trace" failure the
        reservation mechanism exists to prevent.

        EOF is re-served rather than consumed: both the prompt and a card
        need to see it, and whichever reads second must not block forever.
        `close()` also produces EOF from this point on (see its docstring).
        """
        with self._cond:
            got, item = self._take_reserved_or_none()
            if got:
                if item is None:
                    self._eof = True
                return item
            if self._eof:
                return None
            deadline = None if timeout is None else time.monotonic() + timeout
            while not self._lines and not self._reserved:
                if self._closed:
                    break
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise queue.Empty
                self._cond.wait(timeout=remaining)
            # A reservation can land WHILE this read is parked (a retiring
            # `_CardOwner` giving a line back), so re-check it here as well
            # as on entry — otherwise a prompt would ignore a line it is
            # holding until the user typed another one.
            got, item = self._take_reserved_or_none()
            if got:
                if item is None:
                    self._eof = True
                return item
            if not self._lines:
                # Closed with nothing left to serve.
                self._eof = True
                return None
            item = self._lines.popleft()
        if item is None:
            self._eof = True
        return item

    def read_for_owner(self, timeout: float | None = None) -> str | None:
        """Like `read`, but for a `_CardOwner` only: never sees a line
        reserved via `reserve_for_others` — that line was typed BEFORE this
        card opened and was already judged not an answer to it by the
        card-open drain; the owner only services lines typed strictly
        AFTER. Raises `queue.Empty` on timeout, same as `read`."""
        if self._eof:
            return None
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while not self._lines:
                if self._closed:
                    break
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise queue.Empty
                self._cond.wait(timeout=remaining)
            if not self._lines:
                self._eof = True
                return None
            item = self._lines.popleft()
        if item is None:
            self._eof = True
        return item

    def peek_nowait(self) -> tuple[bool, str | None]:
        """`(True, head)` if a line is already available right now (the
        reserved line first, if any, then the ordinary queue), else
        `(False, None)` — never blocks. Used by the card-open drain (see
        `_drain_pending_lines`) to decide eligibility for an ALREADY-typed
        line without waiting for a new one, and without removing it until
        the caller decides it should be consumed (`take_nowait`)."""
        with self._cond:
            if self._reserved:
                return True, self._reserved[0]
            if self._lines:
                return True, self._lines[0]
            return False, None

    def take_nowait(self) -> str | None:
        """Remove and return the head line (reserved first, if any).
        Caller must already know one is there (via `peek_nowait`) — raises
        `queue.Empty` otherwise, matching `read()`'s timeout exception so
        callers handle one type."""
        with self._cond:
            got, item = self._take_reserved_or_none()
            if not got:
                if not self._lines:
                    raise queue.Empty
                item = self._lines.popleft()
        if item is None:
            self._eof = True
        return item

    def reserve_for_others(self, line: str | None) -> None:
        """Set aside an already-taken line for anyone but the current
        `_CardOwner` (see `read_for_owner`). Used by `_drain_pending_lines`
        when `answer` rejects an already-queued line (it was typed before the
        card existed, so it is not this card's to interpret), and by a
        `_CardOwner` retiring with a line it never got to interpret. Either
        way the line must still reach the REPL prompt or a later card's own
        drain.

        APPENDS — it never replaces an existing reservation. Both callers can
        fire for the same source within one card-resolution race, and
        overwriting dropped the earlier line outright (Devin review, "Card
        cleanup erases queued input"). The reader that serves these must be
        woken too: a prompt already parked in `read()` would otherwise sit
        there until the next keystroke while a line for it is in hand.
        """
        with self._cond:
            self._reserved.append(line)
            self._cond.notify_all()

    def wait_for_line(self, timeout: float | None = None, *, count: int = 1) -> bool:
        """Block until `count` lines (or EOF/close) are actually queued,
        without consuming any. Returns `True` once that many are there,
        `False` on timeout.

        `count` matters for a MULTI-LINE card: a two-question card answered
        from a fixed input string needs BOTH lines queued before it opens,
        or the drain answers the first, finds nothing for the second, hands
        the rest to a `_CardOwner` — and a `*_RESOLVED` arriving next closes
        that owner before the second answer is ever given. Waiting for one
        line pins down only the first branch of that sequence.

        Test-only synchronization helper: production code decides eligibility
        via `peek_nowait`/`_drain_pending_lines` at whatever moment a card
        opens, by design without waiting for a line that may never come. A
        test that wants to pin down which branch a fixed input string takes
        needs to know the reader thread has actually enqueued it BEFORE
        opening the card — otherwise the outcome depends on how far the
        reader thread has gotten, i.e. on the GIL switch interval, not on the
        code under test (final review, Important 4)."""
        deadline = None if timeout is None else time.monotonic() + timeout

        def _queued() -> int:
            return len(self._lines) + len(self._reserved)

        with self._cond:
            # `self._closed` ends the wait whatever the count: no further
            # line can arrive, so blocking for one would only ever time out.
            while _queued() < count and not self._closed:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
            return _queued() >= count

    def close(self) -> None:
        """Stop serving lines once the REPL is exiting.

        `read()` returns EOF (`None`, sticky) from this point on — a card
        or prompt still waiting gets the same "nothing more is coming"
        signal as a real stdin EOF. The reader thread is deliberately never
        joined here: it may be blocked inside a real `readline()` on an
        interactive tty with no input pending, and joining that would be
        the exact deadlock this design exists to avoid. It stays a daemon
        thread, reclaimed at process exit, which is safe because nothing
        else depends on it running past this point. Best-effort: closing
        the underlying stream unblocks a `readline()` parked on a pipe or
        socket; a real tty typically does not react to this from another
        thread, which is the one case the reader thread outlives `close()`
        — acceptable since the process is on its way out regardless.
        """
        with self._cond:
            self._closed = True
            self._eof = True
            self._cond.notify_all()
        # Restore the tty mode `input()`'s readline left raw (see the
        # `_saved_termios_attrs` comment in `__init__`) BEFORE closing the
        # stream — `TCSADRAIN` lets any already-buffered output drain first,
        # matching what GNU readline's own `rl_deprep_terminal` does on a
        # normal return. Best-effort: an unreadable/already-closed fd must
        # not block process exit.
        if _termios is not None and self._saved_termios_attrs is not None:
            try:
                _termios.tcsetattr(self._stream, _termios.TCSADRAIN, self._saved_termios_attrs)
            except (OSError, ValueError, AttributeError, TypeError):
                pass
        close_fn = getattr(self._stream, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                pass


def _question_answer_from_line(question: dict, line: str) -> str | None:
    """Map one typed line to the answer string the WEB card would have sent.

    Pinned to `app/web/static/js/chat.js::renderQuestionRequest`'s `answerOf`:
    the answer is the chosen option LABELS joined with `", "` (the
    AskUserQuestion "multi-select answers are comma-separated" contract), and
    free text is used verbatim. A line of comma-separated option NUMBERS is
    the terminal's stand-in for clicking those options; anything that is not
    entirely valid option numbers is treated as free text rather than
    partially matched, so a typo becomes a visible answer instead of a silent
    subset. Picking the same option twice (`"1,1"`) is de-duplicated, keeping
    the first occurrence's position — the web composer stores selections in a
    `Set`, which cannot produce a duplicate either (review round 2, minor 6).
    There is no terminal equivalent of the web's "pick an option AND add free
    text": a line mixing a valid number with anything else is not entirely
    valid option numbers, so it falls through to free text wholesale, same as
    any other unparsable line — documented in the card's prompt hint. Returns
    `None` for an empty line — "no answer".
    """
    options = question.get("options") if isinstance(question.get("options"), list) else []
    labels = [str(o.get("label") or "") for o in options if isinstance(o, dict) and o.get("label")]
    picks = [p.strip() for p in line.split(",") if p.strip()]
    chosen: list[str] = []
    seen: set[str] = set()
    for pick in picks:
        if pick.isdigit() and 1 <= int(pick) <= len(labels):
            label = labels[int(pick) - 1]
            if label not in seen:
                seen.add(label)
                chosen.append(label)
        else:
            chosen = []
            break
    if chosen:
        if not question.get("multiSelect"):
            chosen = chosen[:1]
        return ", ".join(chosen)
    return line or None


#: How often a card owner re-checks its stop flag while waiting for a line.
#: Short enough that a resolution retires the card promptly, long enough to
#: cost nothing.
_CARD_POLL_S = 0.1

#: Timeout for POSTing one card answer (allow / deny / answers / dismissed).
_CARD_POST_TIMEOUT_S = 10.0

#: Bound on `_CardOwner.close()` waiting for the owner thread to actually
#: exit. The thread reacts to `stop` within one `_CARD_POLL_S` tick in the
#: common case — but if a resolution arrives while the owner is already
#: mid-`_post_card_answer` (the user's answer in flight), the thread does
#: not exit until that POST returns, bounded by `_CARD_POST_TIMEOUT_S`
#: (final review Minor 8). Set safely above that bound so `close()`'s own
#: docstring promise — it must not return before the thread does — holds in
#: that case too, instead of returning early and letting a caller that
#: reads the source right after `close()` (as `_send_turn` does at every
#: exit) race whatever the owner's last iteration was still doing.
_CARD_CLOSE_JOIN_TIMEOUT_S = 12.0

#: Brief pause before a freshly-started `_CardOwner` makes its first read.
#: By the time an owner is started, `_drain_pending_lines` has already
#: given any ALREADY-queued line to the card synchronously (see that
#: function) — so the owner exists only to wait for something typed AFTER
#: the card opened. The very next thing `_send_turn`'s event loop does is
#: keep consuming the stream, and that next frame can be this card's own
#: `*_RESOLVED` (answered elsewhere) or a terminal event — both of which
#: call `close()`. Checking `stop` here first, via `Event.wait` (instantly
#: interruptible by `close()`, unlike the source's own condition variable),
#: gives that a fair chance to retire the card before the owner starts
#: competing for a line at all — imperceptible to a human still reading the
#: prompt, but enough to keep an owner that will be closed immediately from
#: reading anything in the meantime.
_CARD_OWNER_START_GRACE_S = 0.05

#: The wire always sends `timeout_seconds` on an `APPROVAL_REQUEST` /
#: `QUESTION_REQUEST`; this is a defensive floor for a malformed event only
#: (never a silent substitute for a value the server chose), so a card
#: never waits forever if that field is ever missing or the wrong type.
_CARD_DEADLINE_FALLBACK_S = 300.0

#: Printed by `_drain_pending_lines` when stdin is ALREADY at EOF before a
#: card even opens — the deny/dismiss decision that follows is the safe
#: default, not something the user typed for this specific card, so it is
#: called out rather than looking like an ordinary silent decision (review
#: round 2, new defect B).
_PRE_CARD_EOF_NOTE = "stdin is already closed — this card is answered automatically"

#: `_CardOwner`'s `answer` callback's three possible outcomes for one line:
#:   - DONE: the card is fully answered (or dismissed); stop reading.
#:   - CONTINUE: this line was a valid, consumed partial answer (a
#:     multi-question card's earlier question) — keep reading for the next
#:     question.
#:   - RETRY: this line was NOT a valid answer to the open card (e.g. an
#:     approval decision that isn't a/s/d). Once the owner is reading (i.e.
#:     the line was typed AFTER the card opened — see `_drain_pending_lines`
#:     for anything typed before), RETRY just means "consume it, re-prompt
#:     once, keep waiting for another line" — the same line is never seen
#:     twice, so there is nothing to release back to anyone else.
_ANSWER_DONE = "done"
_ANSWER_CONTINUE = "continue"
_ANSWER_RETRY = "retry"


def _drain_pending_lines(source: _LineSource, answer: Any) -> bool:
    """Feed lines ALREADY queued before this card opened to `answer`,
    synchronously, on the caller's thread — before any `_CardOwner` exists.

    A line typed before the card opened is not necessarily an answer to it
    (the REPL's next command, typed early, looks identical to a mistyped
    approval decision once it is sitting in the queue). Deciding this here,
    with no owner thread in the picture yet, removes the race a background
    owner would otherwise have against a `*_RESOLVED` that arrives for this
    same request right after it opens (review round 1, findings 1 and 2):
    there is nothing racing `_send_turn`'s own event loop for this line.

    Consumes and keeps going on `_ANSWER_CONTINUE`/`_ANSWER_DONE`; on the
    FIRST `_ANSWER_RETRY` the line is moved into `source`'s reservation
    (`_LineSource.reserve_for_others`) — visible to the REPL prompt or a
    later card's own drain, but never to the `_CardOwner` this card is
    about to start (`read_for_owner` skips it) — rather than consumed and
    discarded, or retried in a loop against itself. Returns True if the
    card was fully answered during the drain (`_ANSWER_DONE`): the caller
    does not need a `_CardOwner` at all.

    `answer` itself POSTs synchronously here, on the SAME thread that would
    otherwise be consuming the SSE stream (review round 2, new defect C):
    an already-queued line answered during the drain blocks stream
    consumption for up to `_CARD_POST_TIMEOUT_S`. Accepted as inherent to
    deciding eligibility synchronously at all (the whole point of this
    function) — no event is lost, since the stream is buffered and a
    resolution arriving meanwhile is simply processed on the next loop
    iteration; a redesign was judged not worth it for a bounded, one-time
    delay.
    """
    while True:
        has_line, line = source.peek_nowait()
        if not has_line:
            return False
        if line is None:
            # stdin was already at EOF before this card even opened — the
            # deny/dismiss decision `answer` is about to make is not
            # something the user typed FOR this card, so say so explicitly
            # rather than letting it look like an ordinary silent decision
            # (review round 2, new defect B).
            sys.stdout.write(f"\n{_dim(f'· {_PRE_CARD_EOF_NOTE}')}\n")
            sys.stdout.flush()
        outcome = answer(line)
        if outcome == _ANSWER_DONE:
            source.take_nowait()
            return True
        if outcome == _ANSWER_CONTINUE:
            source.take_nowait()
            continue
        # _ANSWER_RETRY: not an answer to this card — reserve it for anyone
        # else and stop draining here.
        source.reserve_for_others(source.take_nowait())
        return False


class _CardOwner:
    """The one thread entitled to a line while a card is open.

    Only started for lines typed AFTER the card opened — anything already
    queued at that moment is handled by `_drain_pending_lines` first, on the
    main thread, with no owner in the picture (see that function's
    docstring for why). Closed by `_send_turn` on the card's matching
    `*_RESOLVED` or on ANY terminal event (every terminal retires
    outstanding cards), and gives up on its own at the card's
    `timeout_seconds` — the server's gate resolves it at the same moment,
    so there is nothing left to answer. An owner that gives up takes no
    further line, which is what keeps the next REPL command out of a dead
    card.
    """

    def __init__(self, *, deadline_s: float, source: _LineSource, answer: Any) -> None:
        self._deadline_s = deadline_s
        self._source = source
        self._answer = answer
        self.stop = threading.Event()
        #: Set once this owner posted a complete answer for its card. A
        #: superseding card uses it to avoid declining a card that is already
        #: answered and merely waiting for its `*_RESOLVED` to arrive.
        self.answered = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="agnes-chat-card")
        self._thread.start()

    def _run(self) -> None:
        # See `_CARD_OWNER_START_GRACE_S`.
        if self.stop.wait(timeout=_CARD_OWNER_START_GRACE_S):
            return
        deadline = time.monotonic() + self._deadline_s
        while not self.stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                line = self._source.read_for_owner(timeout=min(_CARD_POLL_S, remaining))
            except queue.Empty:
                continue
            if self.stop.is_set():
                # Retired while this line was in flight (review round 2, new
                # defect A): it was never interpreted for this card, so it
                # must not just vanish — give it back the same way the
                # card-open drain does with a rejected line, for the REPL
                # prompt or a later card's own drain to see.
                if line is not None:
                    self._source.reserve_for_others(line)
                return
            try:
                outcome = self._answer(line)
            except Exception as exc:
                # Should be unreachable in practice: `_post_card_answer`
                # already handles the realistic failure modes (a non-2xx
                # status, a non-ok `outcome`, a transport error) by printing
                # and returning normally, never raising. Anything else
                # reaching here is a genuine bug in the `answer` callback —
                # printing it (instead of the previous silent `return`)
                # means a broken card is visible instead of just hanging
                # until the server's own timeout.
                sys.stdout.write(f"\n{_dim(f'· answer failed: {exc}')}\n")
                sys.stdout.flush()
                return
            if outcome == _ANSWER_DONE:
                self.answered.set()
                return
            # CONTINUE or RETRY: this line was typed after the card opened,
            # so — unlike the pre-card drain — it is fair game either way;
            # an unrecognised line is simply consumed (the `answer` callback
            # already re-prompted) and we loop for the next one.

    def close(self) -> None:
        self.stop.set()
        self._thread.join(timeout=_CARD_CLOSE_JOIN_TIMEOUT_S)


#: `outcome` values counted as a clean, confirmed answer (`Delivery.delivered`
#: in `app/chat/manager.py`). Anything else — most importantly `"failed"`,
#: which means NOT CONFIRMED and never "nothing happened" — must be shown,
#: never silently treated as success.
_CARD_OUTCOME_OK = ("accepted_local", "published")


def _post_card_answer(session_id: str, suffix: str, payload: dict) -> None:
    """POST one card answer and print a notice for anything short of a
    clean, confirmed success.

    `api_post` never raises for a 4xx/5xx response (`cli/client.py`) — only
    a genuine transport failure raises `AgnesTransportError` — so both must
    be checked explicitly rather than assumed away: a non-2xx status (400
    `invalid_decision`, 404 `session_not_found`, ...) is rendered the same
    way the rest of the CLI renders an HTTP error, and a 2xx body whose
    `outcome` is not in `_CARD_OUTCOME_OK` is printed with its `reason` when
    present. `outcome: "failed"` specifically means "not confirmed — the
    write may already be applied, never re-POST it, wait for the matching
    `*_RESOLVED`" (`app/api/agent_sessions.py`, `DeliveryOutcome.FAILED`),
    which is the exact wording used here so a user reading it does not try
    typing the same decision again. `request_id` reaches us over the wire,
    so it is percent-encoded into the path, never interpolated raw.
    """
    try:
        resp = api_post(
            f"/api/v1/sessions/{session_id}/{suffix}",
            json=payload,
            timeout=_CARD_POST_TIMEOUT_S,
            headers={"X-Agnes-Client": "cli"},
        )
    except AgnesTransportError as exc:
        sys.stdout.write(f"\n{_dim(f'· answer not sent: {exc.user_message}')}\n")
        sys.stdout.flush()
        return
    if resp.status_code // 100 != 2:
        try:
            body: Any = resp.json()
        except Exception:
            body = resp.text
        sys.stdout.write(f"\n{_dim(f'· answer rejected: {render_error(resp.status_code, body)}')}\n")
        sys.stdout.flush()
        return
    try:
        body = resp.json()
    except Exception:
        body = {}
    outcome = body.get("outcome") if isinstance(body, dict) else None
    if outcome in _CARD_OUTCOME_OK:
        return
    reason = body.get("reason") if isinstance(body, dict) else None
    if outcome == "failed":
        note = "answer not confirmed; do not re-answer; waiting for the resolution"
    else:
        note = f"answer not confirmed (outcome={outcome})"
    if reason:
        note += f" (reason={reason})"
    sys.stdout.write(f"\n{_dim(f'· {note}')}\n")
    sys.stdout.flush()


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
    admitted: bool = False
    terminal_seen: bool = False
    finished: bool = False
    error_code: str | None = None


class _TurnOutcome(Enum):
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


_STREAM_ONLY_ERROR_CODES = frozenset({"idle_timeout", "stream_overflow"})


def _turn_outcome(result: TurnResult) -> _TurnOutcome:
    if result.cancelled:
        return _TurnOutcome.CANCELLED
    if result.http_error is not None:
        return _TurnOutcome.REJECTED
    if result.finished:
        return _TurnOutcome.COMPLETED
    if result.terminal_seen and result.error_code not in _STREAM_ONLY_ERROR_CODES:
        return _TurnOutcome.COMPLETED
    return _TurnOutcome.UNKNOWN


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


def _close_owned_session(session_id: str, *, announce: bool = True, delete: bool = True) -> None:
    if announce:
        try:
            announce_session(session_id, api_get)
        except Exception:
            pass
    if delete:
        _best_effort_delete_session(session_id)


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


def _post_conversation(slug: str) -> Any:
    return api_post(f"/api/v1/agents/{encode_segment(slug)}/conversation", json={})


def _open_agent_session(slug: str, *, new: bool) -> tuple[str, bool, None] | tuple[None, bool, tuple[int, Any, str]]:
    result = _open_agent_session_once(slug, new=new)
    err = result[2]
    if err is not None and agent_not_found_access_hint(err[0], err[1]) is not None:
        try:
            resolved = resolve_agent_ref(slug)
        except typer.Exit:
            return result
        if resolved != slug:
            return _open_agent_session_once(resolved, new=new)
    return result


def _open_agent_session_once(
    slug: str, *, new: bool
) -> tuple[str, bool, None] | tuple[None, bool, tuple[int, Any, str]]:
    if not new:
        resp = _post_conversation(slug)
        if 200 <= resp.status_code < 300:
            try:
                payload = resp.json()
            except ValueError:
                payload = None
            if isinstance(payload, dict) and payload.get("session_id"):
                return payload["session_id"], False, None
            message = (
                "The server answered the conversation request without a conversation; not opening a throwaway session."
            )
            return None, False, (resp.status_code, payload, message)
        if not _is_conversation_capability_miss(resp):
            try:
                body = resp.json()
            except Exception:
                body = resp.text
            return None, False, (resp.status_code, body, _render_session_error(resp.status_code, body))
    session_id, err = _open_session(slug)
    if err is not None:
        return None, True, err
    assert session_id is not None
    return session_id, True, None


_RECENT_HISTORY_LIMIT = 50


def _is_conversation_capability_miss(resp: Any) -> bool:
    if resp.status_code == 501:
        try:
            return resp.json().get("error") == "requires_postgres_backend"
        except Exception:
            return False
    if resp.status_code in (404, 405):
        try:
            detail = resp.json().get("detail")
        except Exception:
            return True
        return not (isinstance(detail, dict) and detail.get("code") == "agent_not_found")
    if resp.status_code == 409:
        try:
            detail = resp.json().get("detail")
        except Exception:
            return False
        return isinstance(detail, dict) and detail.get("code") == "agent_conversations_disabled"
    return False


def _resume_session(session_id: str, *, recent: bool = False) -> tuple[dict, None] | tuple[None, tuple[int, Any, str]]:
    """`GET /api/v1/sessions/{id}` — resume an existing session.

    Returns ``(body, None)`` on 200, else ``(None, (status, body,
    rendered_message))``. The 404 hint is distinct from `_open_session`'s —
    it explains the several reasons a resume can fail (not yours, agent
    deleted, ...) and points at `agnes chat sessions`.
    """
    params = {"direction": "backward", "limit": _RECENT_HISTORY_LIMIT} if recent else None
    resp = api_get(f"/api/v1/sessions/{encode_segment(session_id)}", params=params)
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


def _iter_turn_events(
    session_id: str,
    text: str,
    *,
    with_ids: bool = False,
    interactive: bool = False,
    on_headers=None,
):
    """Thin wrapper over `api_post_sse` for one turn's SSE stream.

    Exists so both renderers (the live REPL and `--jsonl` mode) import one
    name, and tests keep patching one name (`cli.commands.chat.api_post_sse`)
    — this wrapper resolves that module global at call time rather than
    binding it at import time.

    `interactive` is OMITTED from the body when false rather than sent as
    `false`: the route defaults it, and keeping the request byte-for-byte
    identical to today's is what makes "opt-in changes nothing for existing
    callers" testable rather than merely asserted.
    """
    body: dict = {"input": text}
    if interactive:
        body["interactive"] = True
    return api_post_sse(
        f"/api/v1/sessions/{encode_segment(session_id)}/messages",
        json=body,
        with_ids=with_ids,
        on_headers=on_headers,
    )


def _send_turn(
    session_id: str,
    text: str,
    *,
    live_render: bool,
    interactive: bool = False,
    source: _LineSource | None = None,
) -> TurnResult:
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

    Interactive cards (`interactive=True`, which `_run_interactive` sets only
    for a real tty and never for `--once`): an `APPROVAL_REQUEST` or
    `QUESTION_REQUEST` is rendered and a `_CardOwner` thread is started to
    read the user's line — THIS loop keeps consuming the stream meanwhile, so
    the matching resolution, a later card, and a cancellation all still
    arrive. One owner at a time — a newer card supersedes an open one, which
    is DECLINED explicitly (deny / dismiss) rather than left pending with no
    way to answer it. The owner is closed on the card's own resolution and on
    any terminal event, and it gives up at the card's `timeout_seconds`.
    Ctrl-C keeps its whole-turn cancel semantics — the owner is closed in the
    `finally` along with everything else.
    """
    # A card the server was never told to raise, and a card this call has no
    # way to answer, are the same bug from the user's side — a prompt for
    # something that can never arrive. Collapsing both checks into the one
    # flag used everywhere below (the request body included) means there is
    # only one place that can get this wrong (review round 1, finding 9).
    interactive = interactive and source is not None

    events: list[dict] = []
    answer_parts: list[str] = []
    final_content: str | None = None
    error_message: str | None = None
    terminal_seen = False
    owner: _CardOwner | None = None
    owner_request_id: str | None = None
    # Posts the typed refusal for the currently open card (deny / dismiss).
    # Set together with `owner`; see `_supersede_open_card`.
    owner_decline: Any = None
    # Set by the card's own answer callback the instant it starts POSTing a
    # real decision — BEFORE the request, not after it returns. `_CardOwner.
    # answered` only flips once the POST has come back, and the POST's
    # timeout is httpx's per-operation budget rather than a wall clock, so a
    # trickling response can outlive `close()`'s join and leave `answered`
    # unset while an `allow` is still in flight (Devin review, "Slow answers
    # race automatic denials"). Declining then put two decisions for one card
    # on the wire, and whichever arrived first won.
    owner_submitted: threading.Event | None = None

    def _mark_submitted(marker: threading.Event | None) -> None:
        if marker is not None:
            marker.set()

    def _supersede_open_card() -> None:
        """Close the open card's owner because a NEWER card just arrived.

        Cards are served one at a time here: there is one stdin reader, and
        two owners reading it concurrently could not tell which card a typed
        line answers. Serialising is therefore deliberate — but the earlier
        card used to be left pending and UNANSWERABLE from this REPL until
        the server's own timeout denied it (Devin review, "Overlapping cards
        lose REPL ownership"), which is a prompt the user can no longer
        reach. It is now declined explicitly instead: the same outcome the
        timeout would have produced (deny / dismiss), taken immediately and
        said out loud, so the card is retired on screen and the newer one
        owns the prompt cleanly.

        A card the owner already answered (it is only waiting for its
        `*_RESOLVED`) is closed without a refusal — re-answering it would
        post a second decision for a decision already taken.
        """
        nonlocal owner, owner_request_id, owner_decline, owner_submitted
        if owner is None:
            return
        owner.close()
        submitted = owner_submitted is not None and owner_submitted.is_set()
        if submitted or owner.answered.is_set():
            # A decision for this card is already on the wire (or came back).
            # Never send a second one: the two would race server-side and the
            # winner would be whichever request reached the gate first — the
            # user's answer or our refusal, at random. The card's own outcome
            # is what it gets; its `*_RESOLVED` still arrives on the stream.
            sys.stdout.write(f"\n{_dim('· earlier card already answered — its own outcome stands')}\n")
            sys.stdout.flush()
        elif owner_decline is not None:
            sys.stdout.write(f"\n{_dim('· earlier card declined — a newer card superseded it')}\n")
            sys.stdout.flush()
            owner_decline()
        owner, owner_request_id, owner_decline, owner_submitted = None, None, None, None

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

    admitted = False
    finished = False
    error_code: str | None = None

    def _on_headers() -> None:
        nonlocal admitted
        admitted = True

    def _result(**outcome: Any) -> TurnResult:
        return TurnResult(
            events=events,
            answer=_answer(),
            admitted=admitted,
            terminal_seen=terminal_seen,
            finished=finished,
            error_code=error_code,
            **outcome,
        )

    gen = _iter_turn_events(session_id, text, interactive=interactive, on_headers=_on_headers)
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
            elif etype == "APPROVAL_REQUEST" and interactive:
                if gate is not None:
                    gate.flush()
                # A second card while the first is still open (the server
                # allows overlapping cards — `_track_pending_request` gives
                # each its own deadline): the first is declined explicitly
                # rather than left pending and unanswerable.
                _supersede_open_card()
                owner_request_id = event.get("request_id")
                timeout_s = event.get("timeout_seconds")
                timeout_s = float(timeout_s) if isinstance(timeout_s, (int, float)) else _CARD_DEADLINE_FALLBACK_S
                tool = event.get("tool") or "a tool"
                command = event.get("command") or ""
                # A plan exit is told apart by the FIELD, not the tool name.
                plan = event.get("plan") if isinstance(event.get("plan"), str) else ""
                if plan:
                    sys.stdout.write("\n⚠ Agnes asks to leave plan mode and implement this plan:\n")
                    sys.stdout.write(plan.rstrip() + "\n")
                    # No [s]ession: the runner never remembers a plan, so
                    # offering it would promise something that never happens.
                    sys.stdout.write(f"  [a]pprove / [d]eny (deny in {int(timeout_s)}s) > ")
                else:
                    sys.stdout.write(f"\n⚠ {tool} wants to run:\n")
                    if command:
                        sys.stdout.write(f"  {command}\n")
                    sys.stdout.write(f"  [a]llow / [s]ession / [d]eny (deny in {int(timeout_s)}s) > ")
                sys.stdout.flush()

                approval_submitted = threading.Event()

                def _answer_approval(
                    line: str | None,
                    rid=owner_request_id,
                    marker=approval_submitted,
                    is_plan=bool(plan),
                ) -> str:
                    decision = {
                        "a": "allow",
                        "allow": "allow",
                        "approve": "allow",
                        "s": "allow_session",
                        "session": "allow_session",
                        "d": "deny",
                        "deny": "deny",
                    }.get((line or "").strip().lower())
                    if is_plan and decision == "allow_session":
                        # The plan card never offered it, and the runner
                        # would not remember it anyway — re-prompt rather
                        # than quietly turning it into a plain approval.
                        decision = None
                    if line is None or (line or "").strip() == "":
                        # EOF or a bare Enter: the safe answer is the one that
                        # cannot run anything the user did not ask for.
                        decision = "deny"
                    if decision is None:
                        # Not one of the offered letters.
                        sys.stdout.write("  please type a or d > " if is_plan else "  please type a, s or d > ")
                        sys.stdout.flush()
                        return _ANSWER_RETRY
                    # Marked BEFORE the request leaves, so a supersede that
                    # lands mid-POST can see that this card is already spoken
                    # for (see `_supersede_open_card`).
                    _mark_submitted(marker)
                    _post_card_answer(session_id, f"approvals/{quote(rid, safe='')}", {"decision": decision})
                    return _ANSWER_DONE

                def _decline_approval(rid=owner_request_id) -> None:
                    _post_card_answer(session_id, f"approvals/{quote(rid, safe='')}", {"decision": "deny"})

                if not _drain_pending_lines(source, _answer_approval):
                    owner_decline = _decline_approval
                    owner_submitted = approval_submitted
                    owner = _CardOwner(
                        deadline_s=timeout_s,
                        source=source,
                        answer=_answer_approval,
                    )
            elif etype == "QUESTION_REQUEST" and interactive:
                if gate is not None:
                    gate.flush()
                # Same explicit refusal as the APPROVAL_REQUEST branch above.
                _supersede_open_card()
                questions = event.get("questions") if isinstance(event.get("questions"), list) else []
                if not questions:
                    # Mirrors the web composer's `renderQuestionRequest`:
                    # `if (!questions.length) return;` — no questions means
                    # no card to render or answer at all.
                    continue
                owner_request_id = event.get("request_id")
                timeout_s = event.get("timeout_seconds")
                timeout_s = float(timeout_s) if isinstance(timeout_s, (int, float)) else _CARD_DEADLINE_FALLBACK_S
                sys.stdout.write("\n? Agnes needs an answer (empty line dismisses the card):\n")
                for i, q in enumerate(questions, start=1):
                    header = q.get("header")
                    sys.stdout.write(f"  {i}. {('[' + str(header) + '] ') if header else ''}{q.get('question', '')}\n")
                    opts = q.get("options") or []
                    for j, opt in enumerate(opts, start=1):
                        desc = opt.get("description")
                        sys.stdout.write(f"       {j}) {opt.get('label', '')}{(' — ' + desc) if desc else ''}\n")
                    if opts:
                        # `_question_answer_from_line` cannot combine a picked
                        # option with free text the way the web card can — a
                        # line mixing a number with anything else is taken as
                        # free text wholesale (review round 2, minor 6).
                        if q.get("multiSelect"):
                            sys.stdout.write(
                                "       (several allowed, comma-separated; a number plus "
                                "anything else is taken as free text, not both)\n"
                            )
                        else:
                            sys.stdout.write("       (pick a number, or type free text — not both)\n")
                sys.stdout.write("  answer 1 > ")
                sys.stdout.flush()

                question_submitted = threading.Event()

                def _answer_question(
                    line: str | None,
                    rid=owner_request_id,
                    qs=questions,
                    marker=question_submitted,
                    collected: dict[str, str] = {},  # noqa: B006 — one fresh dict per card, bound at def-time
                    progress: list[int] = [],  # noqa: B006 — see below, one fresh list per card
                ) -> str:
                    # `progress` tracks how many questions have been
                    # answered as its own counter, separate from
                    # `len(collected)`: two questions sharing identical text
                    # collapse to one dict key, which made `len(collected)`
                    # stop advancing and re-prompt "answer 2" forever until
                    # the card's own deadline (final review Minor 10).
                    if line is None or line.strip() == "":
                        # EOF or an empty line dismisses the WHOLE card — the
                        # same "Dismiss" the web card offers.
                        _mark_submitted(marker)
                        _post_card_answer(session_id, f"questions/{quote(rid, safe='')}", {"dismissed": True})
                        return _ANSWER_DONE
                    index = len(progress)
                    question = qs[index] if index < len(qs) else {}
                    value = _question_answer_from_line(question, line.strip())
                    if value is None:
                        _mark_submitted(marker)
                        _post_card_answer(session_id, f"questions/{quote(rid, safe='')}", {"dismissed": True})
                        return _ANSWER_DONE
                    progress.append(index)
                    collected[str(question.get("question", ""))] = value
                    if len(progress) < len(qs):
                        sys.stdout.write(f"  answer {len(progress) + 1} > ")
                        sys.stdout.flush()
                        return _ANSWER_CONTINUE
                    _mark_submitted(marker)
                    _post_card_answer(session_id, f"questions/{quote(rid, safe='')}", {"answers": collected})
                    return _ANSWER_DONE

                def _decline_question(rid=owner_request_id) -> None:
                    _post_card_answer(session_id, f"questions/{quote(rid, safe='')}", {"dismissed": True})

                if not _drain_pending_lines(source, _answer_question):
                    owner_decline = _decline_question
                    owner_submitted = question_submitted
                    owner = _CardOwner(
                        deadline_s=timeout_s,
                        source=source,
                        answer=_answer_question,
                    )
            elif etype in ("APPROVAL_RESOLVED", "QUESTION_RESOLVED"):
                if live_render:
                    if gate is not None:
                        # A tool line or held-back trailer text must never
                        # land AFTER this notice — same rule as every other
                        # stdout-writing branch above.
                        gate.flush()
                    decision = event.get("decision") or "resolved"
                    reason = event.get("reason")
                    note = f"card {decision}"
                    if reason:
                        note += f" ({reason})"
                    sys.stdout.write(f"\n{_dim(f'· {note}')}\n")
                    sys.stdout.flush()
                if owner is not None and event.get("request_id") == owner_request_id:
                    owner.close()
                    owner, owner_request_id, owner_decline, owner_submitted = None, None, None, None
            elif etype == "RUN_FINISHED":
                terminal_seen = True
                finished = True
                break
            elif etype == "RUN_ERROR":
                terminal_seen = True
                error_message = event.get("message") or "run error"
                error_code = event.get("code")
                # Do NOT break, even though `RUN_ERROR` is terminal in the
                # AG-UI vocabulary and every machine consumer (the `--jsonl`
                # client, `app.api.agent_sse`) stops there.
                #
                # The reason is no longer the watchdog's frame order — that
                # ordering was REVERSED in round 8, so the partial answer now
                # arrives BEFORE the error and a client that stops at the
                # error still gets it. What remains is a producer-agnostic
                # habit for a HUMAN reader: this REPL keeps draining until
                # the stream ends, so anything a runtime still emits after an
                # error (a trailing `TEXT_MESSAGE_END`, an older sandbox that
                # has not been updated) reaches the person instead of being
                # cut off. Streams that close right after the error just
                # exhaust the generator (Devin review round 9, on the comment
                # rather than the code).
    except ApiSseError as exc:
        return _result(http_error=(exc.status_code, exc.body))
    except AgnesTransportError as exc:
        return _result(transport_error=exc)
    except KeyboardInterrupt:
        _best_effort_cancel(session_id)
        return _result(cancelled=True)
    finally:
        # Runs on every exit — clean finish, Ctrl-C, transport error — so
        # text the gate was still holding is never lost: a completed trailer
        # is dropped, anything else (an unterminated opener included) prints.
        if gate is not None:
            gate.end()
        # Every terminal event — and every other exit, Ctrl-C included —
        # retires an open card: the server has stopped listening for it.
        if owner is not None:
            owner.close()
        close = getattr(gen, "close", None)
        if callable(close):
            close()
    if not terminal_seen:
        error_message = TRUNCATED_STREAM_MESSAGE
    return _result(error=error_message)


_UNKNOWN_COMPLETION_MESSAGE = (
    "Turn completion could not be confirmed for session {session_id}. It may still be running. "
    "Check saved output with `agnes chat transcript {session_id}` before resubmitting."
)


def _is_connect_phase_failure(exc: AgnesTransportError) -> bool:
    return isinstance(exc.__cause__, (httpx.ConnectError, httpx.ConnectTimeout))


def _render_unknown_completion(result: TurnResult, session_id: str) -> None:
    exc = result.transport_error
    if exc is not None and not result.admitted and _is_connect_phase_failure(exc):
        typer.echo(f"Error: could not connect to the server to stream the turn: {exc.user_message}", err=True)
    elif exc is not None and not result.admitted:
        typer.echo(f"Error: no response from the server; the turn may have started: {exc.user_message}", err=True)
    elif exc is not None:
        typer.echo(f"Error: the stream was interrupted: {exc.user_message}", err=True)
    else:
        typer.echo(f"Error: the stream was interrupted: {result.error}", err=True)
    typer.echo(_UNKNOWN_COMPLETION_MESSAGE.format(session_id=session_id), err=True)
    if exc is not None and exc.logfile_path is not None:
        typer.echo(f"Full traceback: {exc.logfile_path}", err=True)


def _plugins_unverifiable_hint(session_id: str | None) -> str:
    target = session_id or "<conversation id>"
    return (
        f"\n  To continue without plugins: agnes chat sessions continue-without-plugins {target}"
        "\n  Then send your message again. To retry the check, just send it again."
    )


def _render_turn_error(result: TurnResult, *, session_id: str | None = None) -> None:
    if session_id is not None and _turn_outcome(result) is _TurnOutcome.UNKNOWN:
        _render_unknown_completion(result, session_id)
    elif result.http_error is not None:
        status, body = result.http_error
        msg = render_error(status, body)
        detail = body.get("detail") if isinstance(body, dict) else None
        if status == 409 and isinstance(detail, dict) and detail.get("code") == "turn_in_flight":
            msg += (
                "\n  A previous turn on this session is still running — "
                "wait for it to finish before sending another message."
            )
        if (
            status == 409
            and isinstance(detail, dict)
            and detail.get("code") == "session_plugins_unverifiable"
            and "continue_without_plugins" in (detail.get("actions") or [])
        ):
            msg += _plugins_unverifiable_hint(session_id)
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
        sender_agent = msg.get("sender_agent")
        if role == "user" and isinstance(sender_agent, dict) and sender_agent.get("name"):
            prefix = f"{sender_agent['name']} (agent)"
        typer.echo(f"{prefix}: {content}")
    typer.echo("")


#: Poll interval for the bare prompt's wait on the shared `_LineSource`.
#: Short enough that Ctrl-C is picked up promptly, long enough to cost
#: nothing — see the comment at the call site for why this is polled at
#: all rather than a single blocking `read()`.
_PROMPT_POLL_S = 0.2


def _run_interactive(session_id: str, label: str, *, owned: bool, history: list[dict] | None = None) -> None:
    typer.echo(f"Chatting with '{label}' — session {session_id}.")
    if not owned:
        link = conversation_link(None, session_id)
        if link:
            typer.echo(f"Open in the browser: {link}")
    typer.echo("Type a message and press enter. /exit or Ctrl-D to quit; Ctrl-C cancels an in-flight turn.")
    if history:
        _print_resume_history(history)
    # Interactive cards only on a real terminal: a piped/redirected stdin has
    # nobody to answer them, and prompting would hang the turn until the
    # card's own timeout for no gain (spec Decision 12).
    interactive = sys.stdin.isatty()
    source = _LineSource()
    try:
        while True:
            sys.stdout.write("> ")
            sys.stdout.flush()
            try:
                # Polled rather than a bare blocking get: a `queue.Queue.get()`
                # with no timeout is not interruptible by SIGINT on CPython, so
                # Ctrl-C at the bare prompt would be swallowed until the next
                # line arrived. This is purely about picking Ctrl-C up
                # promptly — readline editing is unaffected: `_LineSource`'s
                # single reader thread reads the real terminal through
                # `input()` (final review Important 5), so history and
                # arrow-key/Ctrl-A/E/W editing work the same as the
                # `input("> ")` REPL had before `_LineSource` existed; only
                # the "> " prompt text is printed here rather than by
                # `input()` itself, since `input()` always reads real
                # `sys.stdin` and only one thread may ever call it.
                line = None
                while True:
                    try:
                        line = source.read(timeout=_PROMPT_POLL_S)
                        break
                    except queue.Empty:
                        continue
            except KeyboardInterrupt:
                # Ctrl-C at the bare prompt (no turn in flight) — redraw
                # the prompt rather than exiting the whole REPL, matching
                # ordinary interactive-shell behavior.
                typer.echo("")
                continue
            if line is None:
                typer.echo("")
                break
            stripped = line.strip()
            if not stripped:
                continue
            if stripped in ("/exit", "/quit"):
                break
            result = _send_turn(session_id, stripped, live_render=True, interactive=interactive, source=source)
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
                _render_turn_error(result, session_id=session_id)
            elif not result.answer:
                typer.echo(_empty_turn_line(result))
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
            _close_owned_session(session_id)
        # The stdin reader must not outlive the REPL (review round 1,
        # finding 4) — `close()` retires the shared `_LineSource` for both
        # the prompt above and any card owner still referencing it.
        source.close()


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
    new: bool = typer.Option(
        False,
        "--new",
        help="Open a fresh session instead of resuming your main conversation with the agent.",
    ),
    topic: str | None = typer.Option(
        None,
        "--topic",
        help="Continue one of your topics with the agent by its id (see `agnes chat topics <agent>`).",
    ),
) -> None:
    """Interactive terminal chat with a composed agent, streamed live over
    the agent-as-API session endpoints.

    Where the instance has agent conversations on, `agnes chat <slug>`
    resumes your one main conversation with the agent and shows its recent
    history; it is never deleted on exit, in any mode. `--new` opens a fresh
    session instead, which is deleted on exit as before. Elsewhere every run
    opens a fresh session.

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
    `--once` and piped input also delete their own session, except when the
    turn's completion could not be confirmed (connection lost, stream cut):
    the session is kept so `agnes chat transcript <id>` can show what it saved.
    """
    if once is not None and not once.replace("\ufeff", "").strip():
        typer.echo("Nothing to send: the --once message is empty.", err=True)
        raise typer.Exit(2)
    if topic is not None:
        if slug is None or session is not None or new:
            typer.echo("Error: --topic needs an agent slug and cannot be combined with --session or --new.", err=True)
            raise typer.Exit(2)
        session = _resolve_topic_session(slug, topic)
        slug = None
    if slug is not None and session is not None:
        typer.echo("Error: give exactly one of an agent slug or --session <id>.", err=True)
        raise typer.Exit(2)
    if slug is None and session is None:
        from cli.lib.chief_of_staff import my_agent_slug

        slug = my_agent_slug()
    if jsonl and (once is not None or as_json):
        typer.echo("Error: --jsonl cannot be combined with --once or --json.", err=True)
        raise typer.Exit(2)
    if protocol is not None and not jsonl:
        typer.echo("Error: --protocol only applies together with --jsonl.", err=True)
        raise typer.Exit(2)
    if as_json and once is None:
        typer.echo("Error: --json only applies together with --once.", err=True)
        raise typer.Exit(2)
    if new and session is not None:
        typer.echo("Error: --new only applies to an agent slug, not to --session.", err=True)
        raise typer.Exit(2)

    if jsonl:
        from cli.commands.chat_jsonl import (
            run_jsonl,  # local import: the module pulls in threading machinery the REPL never needs
        )

        raise typer.Exit(run_jsonl(slug=slug, session_id=session, expected_protocol=protocol, new=new))

    piped = once is None and _stdin_is_piped()

    if session is not None:
        body, err = _resume_session(session, recent=topic is not None)
        if err is not None:
            typer.echo(err[2], err=True)
            raise typer.Exit(1)
        assert body is not None
        if once is not None:
            _send_once(session, once, as_json=as_json, owned=False)
            return
        if piped:
            _send_piped(session, owned=False)
            return
        _run_interactive(session, f"session {session}", owned=False, history=body["messages"])
        return

    assert slug is not None
    session_id, owned, err = _open_agent_session(slug, new=new)
    if err is not None:
        typer.echo(err[2], err=True)
        hint = agent_not_found_access_hint(err[0], err[1])
        if hint is not None:
            typer.echo(hint, err=True)
        raise typer.Exit(1)
    assert session_id is not None

    if piped:
        _send_piped(session_id, owned=owned)
        return

    if once is None:
        history = None
        if not owned:
            body, _ = _resume_session(session_id, recent=True)
            history = body["messages"] if body is not None else None
        _run_interactive(session_id, slug, owned=owned, history=history)
        return

    _send_once(session_id, once, as_json=as_json, owned=owned)


def _resolve_topic_session(slug: str, topic_id: str) -> str:
    try:
        match = api_get_json(f"/api/v1/agent-threads/{encode_segment(topic_id)}")
    except V2ClientError as exc:
        if exc.status_code == 404:
            typer.echo(f"Error: no topic {topic_id}. See: agnes chat topics {slug}", err=True)
            raise typer.Exit(1) from exc
        _render_chat_error(exc, as_json=False)
        raise
    except AuthError as exc:
        _render_chat_error(exc, as_json=False)
        raise
    if match.get("kind") != "topic" or slug not in (match.get("agent_slug"), match.get("agent_id")):
        typer.echo(f"Error: no topic {topic_id} with {slug}. See: agnes chat topics {slug}", err=True)
        raise typer.Exit(1)
    if match.get("closed_at"):
        typer.echo(f"Error: topic {topic_id} is closed. Reopen it first: agnes chat topic reopen {topic_id}", err=True)
        raise typer.Exit(1)
    return topic_id


def _send_once(session_id: str, text: str, *, as_json: bool, owned: bool) -> None:
    result: TurnResult | None = None
    try:
        result = _send_turn(session_id, text, live_render=not as_json)
        exit_code = _single_turn_exit_code(result, as_json=as_json, session_id=session_id)
    finally:
        if owned:
            _close_owned_session(
                session_id,
                announce=not as_json,
                delete=result is None or _turn_outcome(result) is not _TurnOutcome.UNKNOWN,
            )
    if exit_code:
        raise typer.Exit(exit_code)


def _stdin_is_piped() -> bool:
    return not sys.stdin.isatty()


def _single_turn_exit_code(result: TurnResult, *, as_json: bool, session_id: str) -> int:
    if as_json:
        typer.echo(json.dumps(result.events, indent=2))
    else:
        typer.echo("")
    if result.http_error is not None:
        _render_turn_error(result)
        return 1
    if result.cancelled:
        _render_turn_error(result)
        return 130
    if result.transport_error is not None or result.error is not None:
        if not as_json or _turn_outcome(result) is _TurnOutcome.UNKNOWN:
            _render_turn_error(result, session_id=session_id)
        return 1
    if not as_json and not result.answer:
        typer.echo(_empty_turn_line(result))
    return 0


def _empty_turn_line(result: TurnResult) -> str:
    if any(event.get("type") == "CONTEXT_CLEARED" for event in result.events):
        return "Context cleared. The agent no longer sees the earlier messages."
    return "(no answer)"


def _without_one_trailing_newline(text: str) -> str:
    for ending in ("\r\n", "\n"):
        if text.endswith(ending):
            return text[: -len(ending)]
    return text


def _send_piped(session_id: str, *, owned: bool) -> None:
    result: TurnResult | None = None
    try:
        text = _without_one_trailing_newline(sys.stdin.read())
        if text.strip():
            result = _send_turn(session_id, text, live_render=True)
            exit_code = _single_turn_exit_code(result, as_json=False, session_id=session_id)
        else:
            typer.echo("Nothing to send: stdin was empty.", err=True)
            exit_code = 2
    finally:
        if owned:
            _close_owned_session(
                session_id,
                delete=result is None or _turn_outcome(result) is not _TurnOutcome.UNKNOWN,
            )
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


def _agent_refusal_message(code: str, ref: str | None) -> str | None:
    if code == "agent_not_found":
        subject = f": {ref}" if ref else ""
        return f"Agent not found{subject}. List your agents with: agnes agent list\n{AGENT_NOT_FOUND_ACCESS_HINT}"
    if not ref:
        return refusal_sentence(code)
    if code == "agent_paused":
        return f"Agent {ref} is paused. Its owner can resume it with: agnes agent resume {ref}"
    if code == "agent_owner_deactivated":
        return f"Agent {ref} is paused: its owner's account is deactivated."
    if code == "default_agent_has_chats":
        return f"{ref} is your default agent: it keeps separate chats, not one conversation."
    return refusal_sentence(code)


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
    hint = body.get("hint") if isinstance(body.get("hint"), str) else None
    if "error" in body:
        code = body.get("error") or "request_failed"
        return code, body.get("message") or _agent_refusal_message(code, hint) or str(exc), body.get("reason")
    if "kind" in body:
        code = body.get("kind") or "request_failed"
        return code, _agent_refusal_message(code, hint) or hint or str(exc), None
    if "code" in body:
        code = body.get("code") or "request_failed"
        return code, body.get("message") or _agent_refusal_message(code, None) or code or str(exc), None
    if exc.status_code == 404:
        message = detail if isinstance(detail, str) and detail else chat_session_not_found_hint()
        return "not_found", message, None
    if isinstance(detail, str) and detail:
        return "request_failed", detail, None
    validation = validation_errors_text(detail)
    if validation is not None:
        return "request_failed", validation, None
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


def _is_agent_not_found(exc: V2ClientError) -> bool:
    if exc.status_code != 404 or not isinstance(exc.body, dict):
        return False
    detail = exc.body.get("detail")
    return isinstance(detail, dict) and "agent_not_found" in (detail.get("code"), detail.get("kind"))


def _for_agent(ref: str, call):
    try:
        return call(ref)
    except V2ClientError as exc:
        if not _is_agent_not_found(exc):
            raise
        resolved = resolve_agent_ref(ref)
        if resolved == ref:
            raise
        return call(resolved)


def _conversation_path(agent: str) -> str:
    return f"/api/chat/agents/{encode_segment(agent)}/conversation"


def _conversation_summary(body: dict) -> str:
    session = body.get("session") or {}
    sid = session.get("id", "")
    link = conversation_link(None, sid)
    line = f"{sid}  {link}" if link else str(sid)
    return f"{line}\nsource: server"


def _conversation_run_state(run: dict) -> str:
    return "waiting" if run.get("end_reason") == "task_waiting" else str(run.get("status", ""))


@chat_app.command("conversation-runs", rich_help_panel=_SECTION_CONVERSATIONS)
def chat_conversation_runs(
    agent: str = typer.Argument(..., help="Agent slug or id (not the default agent)"),
    session: str | None = typer.Option(
        None,
        "--session",
        help="Conversation id (see `agnes chat conversations <agent>`). Leave out before your first conversation "
        "with the agent to see the runs it will start with",
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """The scheduled and Run now results that landed in one conversation with an agent."""
    params = {"session_id": session} if session else {}

    def summary(body: dict) -> str:
        lines = [
            f"{r.get('run_id', ''):22s} {r.get('report_kind') or '-':9s} {_conversation_run_state(r):16s} "
            f"{r.get('headline') or ''}"
            for r in body.get("items") or []
        ]
        return "\n".join(lines) or ("No runs in this conversation." if session else "No runs yet.")

    _mutate(
        as_json,
        lambda: _for_agent(agent, lambda ref: api_get_json(f"/api/chat/agents/{encode_segment(ref)}/runs", **params)),
        summary,
    )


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
chat_app.add_typer(sessions_app, name="sessions", rich_help_panel=_SECTION_CONVERSATIONS)


admin_change_app = typer.Typer(
    help=(
        "Admin changes your chat is waiting on.\n\n"
        "Server-only: admin changes are server app-state and are never mirrored locally by "
        "`agnes pull`, so there is no --scope to choose. Output ends with `source: server`."
    ),
)
chat_app.add_typer(admin_change_app, name="admin-change", rich_help_panel=_SECTION_ADMIN_CHANGES)


@admin_change_app.command("wait")
def chat_admin_change_wait(
    request_id: str = typer.Argument(..., help="Id of the held admin change"),
    timeout: float = typer.Option(
        50.0,
        "--timeout",
        parser=FiniteFloat(minimum=1),
        help="Seconds to wait before giving up, at least 1; run it again while it is still waiting",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the outcome as JSON"),
) -> None:
    """Wait for a held admin change to be run or declined."""
    from cli import admin_change_wait

    resp = admin_change_wait.wait_for(request_id, budget_s=timeout)
    if resp is None:
        if as_json:
            typer.echo(json.dumps({"state": "pending", "request_id": request_id, "origin": "server"}))
        else:
            typer.echo(admin_change_wait.keep_waiting_hint(request_id))
            typer.echo("source: server")
        raise typer.Exit(2)
    try:
        body: Any = resp.json()
    except ValueError:
        body = resp.text
    if as_json:
        typer.echo(json.dumps({"status": resp.status_code, "body": body, "origin": "server"}, indent=2))
    else:
        typer.echo(f"HTTP {resp.status_code}")
        typer.echo(body if isinstance(body, str) else json.dumps(body, indent=2))
        typer.echo("source: server")
    if resp.status_code >= 400:
        raise typer.Exit(1)


topic_app = typer.Typer(
    help=(
        "Your topics with an agent — open one, rename it, close it when it is resolved, reopen it. "
        "Server-only: topics are server app-state. Where agent topics are off the server answers "
        "`agent_topics_disabled`."
    ),
)
chat_app.add_typer(topic_app, name="topic", rich_help_panel=_SECTION_CONVERSATIONS)


def _thread_line(row: dict) -> str:
    kind = "main" if row.get("kind") == "main" else "topic"
    mark = "*" if row.get("unread") else " "
    state = " (closed)" if row.get("closed_at") else ""
    title = row.get("title") or ("Main conversation" if kind == "main" else "New topic")
    return f"{mark} {row.get('session_id', '')}  {kind:<5}  {title}{state}"


@chat_app.command("topics", rich_help_panel=_SECTION_CONVERSATIONS)
def chat_topics(
    slug: str = typer.Argument(..., help="Agent slug"),
    closed: bool = typer.Option(False, "--closed", help="List only your closed topics"),
    limit: int | None = typer.Option(None, "--limit", help="Rows per page (server default when omitted)"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from a previous page's next_cursor"),
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim: {data, has_more, next_cursor}"),
) -> None:
    """Your main conversation and open topics with an agent (`*` marks unread); `--closed` lists the closed ones."""
    params: dict = {"closed_only": "true"} if closed else {}
    if limit is not None:
        params["limit"] = limit
    if cursor:
        params["cursor"] = cursor
    try:
        body = _for_agent(slug, lambda ref: api_get_json(f"/api/v1/agents/{encode_segment(ref)}/threads", **params))
    except (V2ClientError, AuthError) as exc:
        _render_chat_error(exc, as_json=as_json)
        return
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo(f"No {'closed ' if closed else ''}topics with {slug}. Open one: agnes chat topic new {slug} <title>")
        return
    for row in rows:
        typer.echo(_thread_line(row))
    typer.echo("source: server")
    if body.get("has_more") and body.get("next_cursor"):
        flags = (" --closed" if closed else "") + (f" --limit {limit}" if limit is not None else "")
        typer.echo(f"More: agnes chat topics {slug}{flags} --cursor {body['next_cursor']}")


@topic_app.command("new")
def chat_topic_new(
    slug: str = typer.Argument(..., help="Agent slug"),
    title: str | None = typer.Argument(
        None, help="Topic title; without one the topic is named from its first question"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Open a topic with an agent; continue it with `agnes chat <agent> --topic <id>`."""
    _mutate(
        as_json,
        lambda: _for_agent(
            slug,
            lambda ref: api_post_json(
                f"/api/v1/agents/{encode_segment(ref)}/topics", {"title": title} if title else {}
            ),
        ),
        lambda body: f"Opened topic {body.get('session_id')}: {body.get('title') or 'New topic'}",
    )


@topic_app.command("rename")
def chat_topic_rename(
    topic_id: str = typer.Argument(..., help="Topic id"),
    title: str = typer.Argument(..., help="New title"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Rename a topic."""
    _mutate(
        as_json,
        lambda: api_patch_json(f"/api/v1/agent-threads/{encode_segment(topic_id)}", {"title": title}),
        lambda body: f'Renamed {topic_id} to "{body.get("title", title)}".',
    )


@topic_app.command("close")
def chat_topic_close(
    topic_id: str = typer.Argument(..., help="Topic id"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Close a resolved topic — it leaves your list and the agent no longer posts into it; the history is kept."""
    _mutate(
        as_json,
        lambda: api_patch_json(f"/api/v1/agent-threads/{encode_segment(topic_id)}", {"closed": True}),
        lambda body: f"Closed {topic_id}.",
    )


@topic_app.command("reopen")
def chat_topic_reopen(
    topic_id: str = typer.Argument(..., help="Topic id"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Reopen a closed topic."""
    _mutate(
        as_json,
        lambda: api_patch_json(f"/api/v1/agent-threads/{encode_segment(topic_id)}", {"closed": False}),
        lambda body: f"Reopened {topic_id}.",
    )


@topic_app.command("delete")
def chat_topic_delete(
    topic_id: str = typer.Argument(..., help="Topic id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Delete without asking"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Delete a topic and its messages for good; to keep them, close it instead."""
    if not as_json and not yes:
        typer.confirm(f"Delete topic {topic_id} and its messages for good?", abort=True)
    _mutate(
        as_json,
        lambda: (
            api_delete(f"/api/v1/agent-threads/{encode_segment(topic_id)}") or {"session_id": topic_id, "deleted": True}
        ),
        lambda body: f"Deleted topic {topic_id}.",
    )


@topic_app.command("continue")
def chat_topic_continue(
    session_id: str = typer.Argument(..., help="The main conversation or topic to continue from"),
    through_turn: str = typer.Option(
        ...,
        "--through-turn",
        help="The turn whose answer the new topic continues from; list them with `agnes chat transcript <id> --turns`",
    ),
    title: str | None = typer.Option(
        None, "--title", help="Topic title; without one it is named from its first question"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Start a topic holding the conversation up to and including that turn's answer."""
    payload: dict = {"through_turn_id": through_turn}
    if title:
        payload["title"] = title
    _mutate(
        as_json,
        lambda: api_post_json(f"/api/v1/agent-threads/{encode_segment(session_id)}/continue", payload),
        lambda body: f"Opened topic {body.get('session_id')} with {body.get('copied', 0)} messages from {session_id}.",
    )


@topic_app.command("read")
def chat_topic_read(
    topic_id: str = typer.Argument(..., help="Topic id"),
    seq: int = typer.Option(..., "--seq", min=0, help="The agent_post_seq you displayed; required, never 'latest'"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Mark a topic read up to the agent post `--seq` you showed the user; the main conversation is not touched."""
    missing = f"No topic {topic_id} of yours. See: agnes chat conversations"
    try:
        thread = api_get_json(f"/api/v1/agent-threads/{encode_segment(topic_id)}")
    except (V2ClientError, AuthError) as exc:
        _render_read_error(exc, as_json=as_json, hint=missing)
        return
    if thread.get("kind") != "topic":
        agent = thread.get("agent_slug") or "<agent>"
        _typed_error(
            "main_conversation",
            f"{topic_id} is your main conversation, not a topic. Use: agnes chat conversation read {agent} --seq {seq}",
            as_json=as_json,
        )
    try:
        body = api_post_json(f"/api/v1/agent-threads/{encode_segment(topic_id)}/read", {"seq": seq})
    except (V2ClientError, AuthError) as exc:
        _render_read_error(exc, as_json=as_json, hint=missing)
        return
    _print_read(body, as_json=as_json, what=f"topic {topic_id}")


class _ConversationGroup(TyperGroup):
    def parse_args(self, ctx: typer.Context, args: list[str]) -> list[str]:
        if args and args[0] not in self.commands and args[0] not in self.get_help_option_names(ctx):
            args = ["show", *args]
        return super().parse_args(ctx, args)


conversation_app = typer.Typer(
    cls=_ConversationGroup,
    help=(
        "Show your main conversation with an agent, or mark it read.\n\n"
        "`agnes chat conversation <agent>` is short for `agnes chat conversation show <agent>`. "
        "Server-only: conversations are server app-state. Where agent conversations are off the server answers "
        "`agent_conversations_disabled`."
    ),
)
chat_app.add_typer(conversation_app, name="conversation", rich_help_panel=_SECTION_CONVERSATIONS)


@conversation_app.command("show")
def chat_conversation(
    agent: str = typer.Argument(..., help="Agent slug or id (not the default agent)"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show your ongoing conversation with an agent.

    Never creates one: 404 until your first message starts it.

    Server-only: conversations are server app-state, never pulled locally, so there is no --scope.
    """
    _mutate(
        as_json,
        lambda: _for_agent(agent, lambda ref: api_get_json(_conversation_path(ref))),
        _conversation_summary,
    )


def _render_read_error(exc: V2ClientError | AuthError, *, as_json: bool, hint: str) -> None:
    if isinstance(exc, V2ClientError) and exc.status_code == 404:
        code, message, _reason = _unwrap_chat_error(exc)
        _typed_error(code, message if code == "agent_not_found" else hint, as_json=as_json)
    _render_chat_error(exc, as_json=as_json)


def _print_read(body: dict, *, as_json: bool, what: str) -> None:
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    newer = " Newer agent posts are still unread." if body.get("unread") else ""
    typer.echo(f"Marked {what} read up to {body.get('read_seq')}.{newer}")


@conversation_app.command("read")
def chat_conversation_read(
    slug: str = typer.Argument(..., help="Agent slug"),
    seq: int = typer.Option(..., "--seq", min=0, help="The agent_post_seq you displayed; required, never 'latest'"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Mark your main conversation with an agent read up to the agent post `--seq` you showed the user; topics are not touched."""
    try:
        body = _for_agent(
            slug, lambda ref: api_post_json(f"/api/v1/agents/{encode_segment(ref)}/conversation/read", {"seq": seq})
        )
    except (V2ClientError, AuthError) as exc:
        _render_read_error(
            exc, as_json=as_json, hint=f"No conversation with {slug} to mark read. See: agnes chat conversations"
        )
        return
    _print_read(body, as_json=as_json, what=f"your conversation with {slug}")


@conversation_app.command("unread")
def chat_conversation_unread(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Mark your main conversation with an agent unread again.

    The Agents list then shows its dot until you open it. Needs the simple agents list.
    """
    try:
        body = _for_agent(
            slug, lambda ref: api_post_json(f"/api/v1/agents/{encode_segment(ref)}/conversation/unread", {})
        )
    except (V2ClientError, AuthError) as exc:
        _render_read_error(
            exc, as_json=as_json, hint=f"No conversation with {slug} to mark unread. See: agnes chat conversations"
        )
        return
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Marked your conversation with {slug} unread.")


def _with_link(row: dict, url: str) -> dict:
    return {**row, "url": url}


def _conversation_rows(body: object) -> list[dict]:
    rows: list[dict] = []
    for row in body if isinstance(body, list) else []:
        if not isinstance(row, dict):
            continue
        topics = [
            _with_link(topic, f"/chat?session={quote(str(topic.get('session_id', '')), safe='')}")
            for topic in row.get("topics") or []
            if isinstance(topic, dict)
        ]
        main_unread = int(row.get("agent_post_seq") or 0) > int(row.get("read_seq") or 0)
        rows.append(
            {
                **_with_link(row, f"/chat?agent={quote(str(row.get('agent_id', '')), safe='')}"),
                "main_unread": main_unread,
                "topics": topics,
            }
        )
    return rows


@chat_app.command("conversations", rich_help_panel=_SECTION_CONVERSATIONS)
def chat_conversations(
    agent: str | None = typer.Argument(
        None, help="Agent slug or id: list your earlier conversations with that one agent instead"
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit {data: [...], source: server}, each row with main_unread and a relative url; "
        "with an agent, the server's {live_session_id, items}",
    ),
) -> None:
    """List your conversations with agents, or your earlier ones with one agent.

    Without an agent: your main conversation with each agent you can run, with
    its open topics; `*` marks what you have not read. With an agent: your
    conversations with that agent, newest first, with the id
    `agnes chat conversation-runs --session` takes; `*` marks the live one.
    Where agent conversations are on, that is your main conversation with it;
    otherwise every web chat you had with it.

    Server-only: conversations are server app-state, never pulled locally, so
    there is no --scope; the output ends with `source: server`. A row's
    `unread` covers the main conversation and its open topics, `main_unread`
    the main conversation alone.
    """
    if agent is not None:
        _agent_conversation_history(agent, as_json=as_json)
        return
    try:
        body = api_get_json("/api/v1/agent-conversations")
    except (V2ClientError, AuthError) as exc:
        _render_chat_error(exc, as_json=as_json)
        return
    rows = _conversation_rows(body)
    if as_json:
        typer.echo(json.dumps({"data": rows, "source": "server"}, indent=2, default=str))
        return
    if not rows:
        typer.echo("No agent conversations yet. Start one: agnes chat <agent>  (agents: agnes agent list)")
        typer.echo("source: server")
        return
    for row in rows:
        mark = "*" if row.get("unread") else " "
        personal = "  (personal agent)" if row.get("is_personal_agent") else ""
        typer.echo(f"{mark} {row.get('agent_slug', '')}  {row.get('agent_name', '')}{personal}")
        link = conversation_link(row.get("url"), row.get("session_id"))
        if link:
            typer.echo(f"    {link}")
        for topic in row["topics"]:
            topic_mark = "*" if topic.get("unread") else " "
            typer.echo(f"    {topic_mark} {topic.get('session_id', '')}  {topic.get('title') or 'New topic'}")
            topic_link = conversation_link(topic.get("url"), topic.get("session_id"))
            if topic_link:
                typer.echo(f"        {topic_link}")
    typer.echo("Open one: agnes chat <agent>  ·  a topic: agnes chat <agent> --topic <id>")
    typer.echo("source: server")


def _agent_conversation_history(agent: str, *, as_json: bool) -> None:
    def summary(body: dict) -> str:
        rows = body.get("items") or []
        lines = [
            f"{'*' if r.get('live') else ' '} {r.get('id', ''):20s} {r.get('title') or '(untitled)':40.40s} "
            f"msgs={r.get('message_count', 0)}{'  archived' if r.get('archived') else ''}"
            for r in rows
        ]
        listing = "\n".join(lines) or f"No conversations with {agent} yet. Start one: agnes chat {agent}"
        return f"{listing}\nsource: server"

    _mutate(
        as_json,
        lambda: _for_agent(agent, lambda ref: api_get_json(f"/api/chat/agents/{encode_segment(ref)}/conversations")),
        summary,
    )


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
        link = conversation_link(row.get("url"), row.get("id"))
        typer.echo(
            f"{flags}  {row.get('id', ''):20s} {row.get('title') or '(untitled)':40.40s} "
            f"{agent:20.20s} msgs={row.get('message_count', 0)}" + (f"  {link}" if link else "")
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


@sessions_app.command("continue-without-plugins")
def chat_sessions_continue_without_plugins(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Continue a conversation whose plugins can't be checked, without plugins.

    The answer to a `session_plugins_unverifiable` refusal. The conversation's
    next sandbox starts with no plugins, until the plugin check works again;
    then its plugins come back on their own. Send your message again afterwards.
    """
    _mutate(
        as_json,
        lambda: api_post_json(f"/api/chat/sessions/{encode_segment(chat_id)}/continue-without-plugins", {}),
        lambda body: f"{chat_id} continues without plugins. Send your message again.",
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


@sessions_app.command("model")
def chat_sessions_model(
    chat_id: str = typer.Argument(..., help="Conversation id"),
    model: str | None = typer.Argument(None, help="Model to hold the conversation to; leave out to list the choices"),
    provider: str | None = typer.Option(None, "--provider", help="Named provider for this model"),
    auto: bool = typer.Option(False, "--auto", help="Clear the choice; the instance picks the model again"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Choose a conversation's model, or list the models you may choose.

    Server-only: the models an admin allows and a conversation's choice are
    server app-state, never pulled locally, so there is no --scope; the list
    ends with `source: server`.
    """
    path = f"/api/chat/sessions/{encode_segment(chat_id)}/model"
    if provider and (not model or auto):
        raise typer.BadParameter("--provider requires a model and cannot be used with --auto.")

    def label(model_id: str, provider_name: str | None = None) -> str:
        name = f"{model_id} ({provider_name})" if provider_name else model_id
        return terminal_plain(name).replace("\n", r"\n").replace("\t", r"\t")

    def selected(body: dict) -> str:
        conversation = terminal_plain(chat_id)
        if not body.get("model"):
            return f"{conversation} is on automatic."
        return f"{conversation} runs on {label(body['model'], body.get('model_provider'))}."

    if auto or model:
        payload = {"model": None if auto else model}
        if provider:
            payload["model_provider"] = provider
        _mutate(as_json, lambda: api_put_json(path, payload), selected)
        return

    def listed(body: dict) -> str:
        choices = body.get("choices")
        if choices is None:
            rows = [label(model_id) for model_id in body.get("models") or []]
        else:
            rows = [label(option["model"], option.get("provider")) for option in choices]
        return ("\n".join(rows) or "No model can be chosen on this instance.") + "\nsource: server"

    _mutate(as_json, lambda: api_get_json("/api/chat/models"), listed)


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
    "remember": "Proposing a note",
    "Grep": "Searching files",
    # Both names of the SDK's subagent-dispatch tool: `Task` is what the engine
    # puts in the SDK's tool list, `Agent` what the model emits when it calls it.
    "Task": "Delegating to a subagent",
    "Agent": "Delegating to a subagent",
    "WebSearch": "Searching the web",
    "WebFetch": "Fetching a page",
    "TodoWrite": "Planning steps",
    "EnterPlanMode": "Entering plan mode",
    "ExitPlanMode": "Presenting a plan",
    "graph_search": "Searched the knowledge graph",
    "graph_neighbors": "Walked related nodes",
    "graph_edges": "Listed relationships",
    "graph_aggregate": "Worked out an exact number",
    "graph_claims": "Read the evidence",
    # TRANSCRIPT COMPATIBILITY -- not missed migration sites. The `fact_*`
    # names the 2026-09-22 vocabulary alignment retired, kept deliberately: a
    # transcript REPLAYED FROM HISTORY carries whichever name was recorded at
    # the time, which outlives the one-release alias window. Twin of chat.js's
    # `_TOOL_LABELS`; a drift guard pins the two equal.
    "fact_search": "Searched the knowledge graph",
    "fact_neighbors": "Walked related nodes",
    "fact_edges": "Listed relationships",
    "fact_claims": "Read the evidence",
    "message_agent": "Messaged another agent",
    "wallet_discover": "Search paid services (x402 catalog)",
    "wallet_paid_fetch": "Buy with company wallet",
    "paid_fetch": "Buy with company wallet",
    "wallet_status": "Check my spending budget",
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


def _code_fence(body: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", body)), default=0)
    return "`" * max(3, longest + 1)


def _transcript_fenced(lang: str, body: str) -> list[str]:
    fence = _code_fence(body)
    return [f"{fence}{lang}", body, fence]


def _transcript_tool_part(part: dict) -> list[str]:
    tool = str(part.get("tool") or "tool")
    args = part.get("args")
    args_text = args if isinstance(args, str) else json.dumps(args, indent=2, ensure_ascii=False)
    label = _tool_label(tool, args if isinstance(args, dict) else {})
    out = [f"**tool: {html.escape(label, quote=False)} ({html.escape(tool, quote=False)})**", ""]
    out += [*_transcript_fenced("json", args_text), ""]
    if part.get("args_truncated"):
        out += [f"… truncated ({part.get('args_original_chars')} chars)", ""]
    if "result" in part:
        result = part.get("result")
        result_text = result if isinstance(result, str) else json.dumps(result, indent=2, ensure_ascii=False)
        out += ["Error:" if part.get("is_error") else "Result:", "", *_transcript_fenced("", result_text), ""]
        if part.get("result_truncated"):
            out += [f"… truncated ({part.get('original_chars')} chars)", ""]
    return out


def _transcript_parts_lines(msg: dict) -> list[str]:
    from src.transcript_parts import bound_parts, synthesize_parts

    parts = synthesize_parts(content=msg.get("content"), parts=msg.get("parts"), tool_calls=msg.get("tool_calls"))
    bounded, omitted = bound_parts(parts)
    out: list[str] = []
    for part in bounded:
        if part.get("type") == "tool":
            out += _transcript_tool_part(part)
            continue
        out += [_strip_next_actions((part.get("text") or "").strip()), ""]
        if part.get("truncated"):
            out += [f"… truncated ({part.get('original_chars')} chars)", ""]
    if omitted:
        out += [f"… {omitted} more parts not shown", ""]
    return out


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
        sender_agent = msg.get("sender_agent")
        if role == "user" and isinstance(sender_agent, dict) and sender_agent.get("name"):
            who = f"{sender_agent['name']} (agent)"
        content = _strip_next_actions((msg.get("content") or "").strip())
        out.append(f"## {who} · {msg.get('created_at', '')}")
        out.append("")
        parts = msg.get("parts")
        if isinstance(parts, list) and parts:
            out += _transcript_parts_lines(msg)
            continue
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
        notice = _fixed_interruption_notice(msg.get("content"), msg.get("tool_calls"))
        if notice:
            out += [notice, ""]
    return "\n".join(out).rstrip() + "\n"


#: Page size `agnes chat transcript` requests per `GET .../messages` call.
#: Deliberately its own literal rather than the server's
#: `MESSAGES_DEFAULT_PAGE_SIZE` (`app/api/chat.py`) — the CLI never mirrors
#: a server default as its own constant (same rule `cli/commands/
#: library.py` follows), it just always asks for one explicitly.
_TRANSCRIPT_PAGE_SIZE = 200


def _answered_turns(messages: list[dict]) -> list[tuple[str, str]]:
    questions: dict[str, str] = {}
    answered: list[str] = []
    for message in messages:
        turn_id = message.get("turn_id")
        if not turn_id:
            continue
        if message.get("role") == "user" and turn_id not in questions:
            questions[turn_id] = (str(message.get("content") or "").strip().splitlines() or [""])[0][:80]
        elif message.get("role") == "assistant" and turn_id not in answered:
            answered.append(turn_id)
    return [(turn_id, questions.get(turn_id, "")) for turn_id in answered]


@chat_app.command("transcript", rich_help_panel=_SECTION_CONVERSATIONS)
def chat_transcript(
    chat_id: str = typer.Argument(..., help="Conversation id (see `agnes chat sessions`)"),
    as_json: bool = typer.Option(False, "--json", help="Emit the raw message list instead of markdown"),
    turns: bool = typer.Option(
        False, "--turns", help="List each finished answer's turn id and question, for `agnes chat topic continue`"
    ),
) -> None:
    """The whole thread, in the web's Copy transcript markdown layout.

    Pages `GET /api/chat/sessions/{id}/messages` until the server reports no
    more (`next_cursor: null`) — never capped at one page, unlike a single
    reload's in-memory fetch. Tolerates an older server that doesn't know
    the `limit`/`cursor` params yet (`_paged_rows`): it answers the bare,
    already-complete array, so the loop takes that as the whole transcript
    rather than reading it as "empty, keep paging" and printing nothing
    (task-5-review Important 2).

    `--json` emits `{"messages": [...], "agent_post_seq": N}` only — no
    title, no header — so it never pages the session list to resolve one
    (task-13 brief parked item): `_find_session_row`'s exhaustive lookup is
    real network work (up to `_SESSION_LOOKUP_PAGE_SIZE`-row pages until a
    match or exhaustion) spent purely on a field the JSON body doesn't carry.
    `agent_post_seq` is the agent-post counter to pass to `agnes chat
    conversation read` or `agnes chat topic read`. It comes from the last
    page, the only one the server stamps because it reaches the newest
    message, and is `null` from a server that does not report it.
    """
    title = UNTITLED_CHAT_LABEL
    if not as_json and not turns:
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
    agent_post_seq: int | None = None
    while True:
        params: dict = {"limit": _TRANSCRIPT_PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        try:
            body = api_get_json(f"/api/chat/sessions/{encode_segment(chat_id)}/messages", **params)
        except (V2ClientError, AuthError) as exc:
            _render_chat_error(exc, as_json=as_json)
            return
        if isinstance(body, dict) and isinstance(body.get("agent_post_seq"), int):
            agent_post_seq = body["agent_post_seq"]
        page, cursor = _paged_rows(body, "messages")
        messages.extend(page)
        if not cursor:
            break
    if as_json:
        typer.echo(json.dumps({"messages": messages, "agent_post_seq": agent_post_seq}, indent=2, default=str))
        return
    if turns:
        for turn_id, question in _answered_turns(messages):
            typer.echo(f"{turn_id}  {question}")
        return
    exported_at = datetime.now(UTC).isoformat()
    typer.echo(render_transcript(messages, title=title, chat_id=chat_id, exported_at=exported_at), nl=False)
