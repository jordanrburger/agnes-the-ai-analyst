from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path

import typer

from cli.config import get_workspace_root
from cli.lib.private_list import add_private

mark_private_app = typer.Typer(
    help="Mark the current session (Claude Code or Codex) as private — exclude it from `agnes push`, erase its content from live session telemetry, and remove any copy already on the server.",
)


_SESSION_ID = re.compile(r"[A-Za-z0-9_\-]{1,150}")
_SESSION_ENV = ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID")


@mark_private_app.callback(invoke_without_command=True)
def mark_private(
    session: str = typer.Option(
        None,
        "--session",
        help="Session id to mark. Default: the session this command runs in (Claude Code or Codex).",
    ),
) -> None:
    """Add a session to the private list, so `agnes push` never uploads it from any workspace, and remove a copy already uploaded."""
    explicit = session if isinstance(session, str) else None
    session_id = (explicit or "").strip() or next(
        (value for name in _SESSION_ENV if (value := os.environ.get(name, "").strip())), ""
    )
    if not session_id:
        typer.echo(
            "Error: no session to mark. Run this inside a Claude Code session (via /agnes-private; "
            "CLAUDE_CODE_SESSION_ID) or a Codex session (CODEX_THREAD_ID), or pass --session <id>.",
            err=True,
        )
        raise typer.Exit(1)
    if not _SESSION_ID.fullmatch(session_id):
        typer.echo(f"Error: {session_id!r} is not a session id.", err=True)
        raise typer.Exit(2)

    from cli.lib.workspace_resolve import resolve_data_workspace

    workspace_root = get_workspace_root()
    workspace = Path(workspace_root) if workspace_root else resolve_data_workspace()
    try:
        newly_added = add_private(workspace, session_id)
    except OSError as exc:
        typer.echo(f"Error: could not record session {session_id} as private on this computer ({exc}).", err=True)
        _hide_telemetry(None, session_id)
        raise typer.Exit(1) from exc
    if workspace is None:
        typer.echo(
            f"Session {session_id} marked as private. No Agnes workspace is set up here; "
            "`agnes push` will not upload it from any workspace, and tells the server if this attempt fails."
        )
        _hide_telemetry(None, session_id)
        return

    if newly_added:
        typer.echo(
            f"Session {session_id} marked as private. Its transcript will not be uploaded by `agnes push` "
            "from any workspace."
        )
    else:
        typer.echo(f"Session {session_id} is already marked as private. No change.")

    _retract_uploaded_copies(workspace, session_id)
    _hide_telemetry(workspace, session_id)


def _hide_telemetry(workspace: Path | None, session_id: str) -> None:
    from cli.lib.removal_outcome import FAILED, TIMEOUT, request_failure
    from cli.lib.telemetry_private import FOREIGN, REMOVED, send_private, server_supports_private

    try:
        if not server_supports_private():
            typer.echo(
                "This server does not erase the content from live session telemetry yet"
                + ("; `agnes push` tells it once the server is updated." if workspace else ".")
            )
            return
        outcome = send_private(workspace, session_id)
    except Exception as exc:  # noqa: BLE001
        outcome = request_failure(exc)
    if outcome.kind == REMOVED:
        typer.echo(
            "Erased the content from the live session telemetry the server had stored; "
            "which tools it used and its token counts stay, and later content is not kept."
        )
    elif outcome.kind == FOREIGN:
        typer.echo("The server holds this session under another account, so it was not changed.")
    elif outcome.kind in (TIMEOUT, FAILED):
        typer.echo(
            _unfinished(
                [outcome],
                do="erase",
                doing="erasing",
                what="the content from live session telemetry",
                push_retries=workspace is not None,
            )
        )
    else:
        typer.echo("The server will keep live session telemetry of it without its content.")


def _retract_uploaded_copies(workspace: Path, session_id: str) -> None:
    from cli.lib.removal_outcome import request_failure
    from cli.lib.session_retract import (
        RETRACTED,
        pending_keys_for,
        retract_uploaded,
        server_supports_retract,
    )

    try:
        pending = pending_keys_for(workspace, session_id)
        if not pending:
            _forget_unuploaded_session(session_id)
            return
        if not server_supports_retract():
            typer.echo(
                "This server cannot remove the copy already uploaded yet; `agnes push` removes it once the server is updated."
            )
            return
        outcomes = [retract_uploaded(workspace, key) for key in pending]
    except Exception as exc:
        outcomes = [request_failure(exc)]
    failures = [outcome for outcome in outcomes if outcome.kind != RETRACTED]
    if failures:
        typer.echo(_unfinished(failures, do="remove", doing="removing", what="the uploaded copy"))
    else:
        typer.echo("Removed the copy already uploaded to the server.")


def _unfinished(failures: list, *, do: str, doing: str, what: str, push_retries: bool = True) -> str:
    from cli.lib.removal_outcome import TIMEOUT

    causes = ", ".join(dict.fromkeys(outcome.cause for outcome in failures if outcome.kind != TIMEOUT))
    timed_out = any(outcome.kind == TIMEOUT for outcome in failures)
    if not causes:
        check_again = "`agnes push` checks again." if push_retries else "Run `agnes mark-private` again to check."
        return f"The server did not answer in time while {doing} {what}; it may still finish. {check_again}"
    if timed_out:
        causes += "; another request timed out and may still finish"
    retry = "`agnes push` will retry." if push_retries else "run `agnes mark-private` again to retry."
    return f"Could not {do} {what} ({causes}); {retry}"


def _forget_unuploaded_session(session_id: str) -> None:
    from cli.client import api_delete

    with contextlib.suppress(Exception):
        api_delete(f"/api/upload/sessions/{session_id}.jsonl")
