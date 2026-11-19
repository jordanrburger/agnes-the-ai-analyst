from __future__ import annotations

import os
import re

import typer

restrict_session_app = typer.Typer(
    help="Restrict a session or chat so only its participants and a super admin read it.",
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
    chat: str = typer.Option(None, "--chat", help="Chat id to restrict instead of a session: a chat you take part in."),
) -> None:
    """Keep a session or a chat stored but readable only by its participants and a super admin; `--release` removes a session's restriction."""
    from cli.client import api_put

    chat_id = (chat if isinstance(chat, str) else "").strip()
    if chat_id and release:
        typer.echo("Error: a chat's restriction cannot be removed; ask a super admin to change its decision.", err=True)
        raise typer.Exit(2)
    if chat_id:
        _send(api_put, chat_id, release, "chat")
        return
    explicit = session if isinstance(session, str) else None
    session_id = (explicit or "").strip() or next(
        (value for name in _SESSION_ENV if (value := os.environ.get(name, "").strip())), ""
    )
    if not session_id:
        typer.echo(
            "Error: no session to restrict. Pass --session <id> or run this inside a Claude Code or Codex session.",
            err=True,
        )
        raise typer.Exit(1)
    _send(api_put, session_id, release, "analyst")


def _send(api_put, session_id: str, release: bool, source: str) -> None:
    noun = "chat" if source == "chat" else "session"
    if not _SESSION_ID.fullmatch(session_id):
        typer.echo(f"Error: {session_id!r} is not a {noun} id.", err=True)
        raise typer.Exit(2)

    body: dict = {"restricted": not release}
    if source == "chat":
        body["source"] = "chat"
    resp = api_put(f"/api/upload/restricted-sessions/{session_id}", json=body)
    if resp.status_code == 200:
        if release:
            typer.echo(f"Removed the restriction on {noun} {session_id}. The rating's decision applies again.")
        else:
            typer.echo(f"The {noun} {session_id} is restricted: only its participants and a super admin can read it.")
        return
    if resp.status_code == 404:
        detail = (
            resp.json().get("detail") if resp.headers.get("content-type", "").startswith("application/json") else None
        )
        if isinstance(detail, dict) and detail.get("error") == "session_sensitivity_disabled":
            typer.echo(
                "Error: this server does not check session sensitivity, so there is nothing to restrict.", err=True
            )
        elif source == "chat":
            typer.echo(f"Error: chat {session_id} is not a chat you take part in on this server.", err=True)
        else:
            typer.echo(f"Error: session {session_id} is not one of your analysed sessions on this server.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Error: the server refused the request (HTTP {resp.status_code}).", err=True)
    raise typer.Exit(1)
