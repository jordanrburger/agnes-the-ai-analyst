from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import typer

from src.clients import CLAUDE_CODE, client_ids

hook_app = typer.Typer(help="Client hook entry points (internal)", no_args_is_help=True)

_SESSION_ENV = ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID")


def _client_option(value: str) -> str:
    if value not in client_ids():
        raise typer.BadParameter(f"unknown client {value!r} (known: {', '.join(client_ids())})")
    return value


def _read_payload() -> dict:
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _agnes_launcher() -> str | None:
    found = shutil.which("agnes")
    if found:
        return found
    argv0 = Path(sys.argv[0])
    return str(argv0.resolve()) if argv0.name.startswith("agnes") else None


def _spawn_detached(argv: list[str]) -> None:
    launcher = _agnes_launcher() if argv and argv[0] == "agnes" else argv[0]
    if not launcher:
        typer.echo("agnes launcher not found; skipping detached run", err=True)
        return
    from cli.profile import active_profile

    try:
        subprocess.Popen(
            [launcher, "--profile", active_profile(), *argv[1:]],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as exc:
        typer.echo(f"could not start {argv[:2]}: {exc}", err=True)


def _problem_context(workspace: Path) -> str | None:
    from cli.commands.statusline import _session_start_context

    return _session_start_context(workspace)


def _workspace() -> Path:
    from cli.commands.statusline import _update_report_workspace

    return _update_report_workspace()


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _apply_content_policy(payload: dict) -> None:
    try:
        from cli.lib.content_export import governing_workspace, read_policy, withholds_content
        from cli.lib.server_features import TELEMETRY_HONOURS_CONTENT_EXPORT, cached_server_features

        if TELEMETRY_HONOURS_CONTENT_EXPORT not in cached_server_features():
            return
        workspace = governing_workspace(Path(_text(payload.get("cwd")) or os.getcwd()))
        if workspace is None or not withholds_content(read_policy(workspace)):
            return
        session_id = _text(payload.get("session_id")) or next(filter(None, map(os.environ.get, _SESSION_ENV)), "")
        if session_id:
            _spawn_detached(["agnes", "mark-private", "--session", session_id])
    except Exception as exc:  # noqa: BLE001
        typer.echo(f"agnes hook: {exc}", err=True)


@hook_app.command("content-policy")
def content_policy() -> None:
    """Mark the session private when its workspace's export policy is off."""
    _apply_content_policy(_read_payload())


@hook_app.command("session-start")
def session_start(client: str = typer.Option(..., "--client", callback=_client_option)) -> None:
    """Report update problems, apply the export policy, start an update."""
    _apply_content_policy(_read_payload())
    try:
        context = _problem_context(_workspace())
    except Exception as exc:  # noqa: BLE001 — a hook must never fail the session
        typer.echo(f"agnes hook: {exc}", err=True)
        context = None
    if context:
        if client == "codex":
            typer.echo(
                json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}})
            )
        else:
            typer.echo(context)
    _spawn_detached(["agnes", "update", "--quiet"])


@hook_app.command("session-end")
def session_end(client: str = typer.Option(..., "--client", callback=_client_option)) -> None:
    """Start `agnes push --quiet` detached, passing the transcript when the payload names one."""
    payload = _read_payload()
    argv = ["agnes", "push", "--quiet"]
    if client != CLAUDE_CODE.id:
        argv += ["--client", client]
        transcript = payload.get("transcript_path")
        if isinstance(transcript, str) and transcript:
            argv += ["--transcript", transcript]
        cwd = payload.get("cwd")
        if isinstance(cwd, str) and cwd:
            argv += ["--workspace", cwd]
    _spawn_detached(argv)


@hook_app.command("open-items")
def open_items() -> None:
    """Show one open item the answer touched, to the person only."""
    from cli.lib.open_items import run_stop_hook

    run_stop_hook()
