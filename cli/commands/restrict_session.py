from __future__ import annotations

import os
import re

import typer

restrict_session_app = typer.Typer(
    help="Restrict a session so only you and a super admin read it.",
)

_SESSION_ID = re.compile(r"[A-Za-z0-9_\-]{1,150}")
_SESSION_ENV = ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID")


@restrict_session_app.callback(invoke_without_command=True)
def restrict_session(
    session: str = typer.Option(
        None,
        "--session",
        help="Session id to restrict. Default: the session this command runs in (Claude Code or Codex).",
    ),
    release: bool = typer.Option(False, "--release", help="Remove the restriction instead of setting it."),
) -> None:
    """Keep a session stored but readable only by you and a super admin; `--release` removes your restriction."""
    from cli.client import api_put

    explicit = session if isinstance(session, str) else None
    session_id = (explicit or "").strip() or next(
        (value for name in _SESSION_ENV if (value := os.environ.get(name, "").strip())), ""
    )
    if not session_id:
        typer.echo("Error: no session to restrict. Pass --session <id> or run this inside a Claude Code or Codex session.", err=True)
        raise typer.Exit(1)
    if not _SESSION_ID.fullmatch(session_id):
        typer.echo(f"Error: {session_id!r} is not a session id.", err=True)
        raise typer.Exit(2)

    resp = api_put(f"/api/upload/restricted-sessions/{session_id}", json={"restricted": not release})
    if resp.status_code == 200:
        if release:
            typer.echo(f"Removed your restriction on session {session_id}. The model's decision applies again.")
        else:
            typer.echo(f"Session {session_id} is restricted: only you and a super admin can read it.")
        return
    if resp.status_code == 404:
        detail = resp.json().get("detail") if resp.headers.get("content-type", "").startswith("application/json") else None
        if isinstance(detail, dict) and detail.get("error") == "session_sensitivity_disabled":
            typer.echo("Error: this server does not check session sensitivity, so there is nothing to restrict.", err=True)
        else:
            typer.echo(f"Error: session {session_id} is not one of your analysed sessions on this server.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Error: the server refused the request (HTTP {resp.status_code}).", err=True)
    raise typer.Exit(1)
