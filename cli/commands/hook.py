"""`agnes hook` — the entry point client hooks call (hidden from top-level help).

One command per hook event, client-neutral: a client's hook config runs
``agnes hook session-start --client <id>`` and this module turns the client's
payload into the same behaviour every client gets. A hook must never fail a
session, so every path exits 0.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import typer

from src.clients import client_ids

hook_app = typer.Typer(help="Client hook entry points (internal)", no_args_is_help=True)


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
    """Start ``argv`` fully detached; ``argv[0]`` ``"agnes"`` resolves to the launcher."""
    launcher = _agnes_launcher() if argv and argv[0] == "agnes" else argv[0]
    if not launcher:
        typer.echo("agnes launcher not found; skipping detached run", err=True)
        return
    try:
        subprocess.Popen(
            [launcher, *argv[1:]],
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


@hook_app.command("session-start")
def session_start(client: str = typer.Option(..., "--client", callback=_client_option)) -> None:
    """Report update problems to the model, then start `agnes update` detached."""
    _read_payload()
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
    argv = ["agnes", "push", "--quiet", "--client", client]
    transcript = payload.get("transcript_path")
    if isinstance(transcript, str) and transcript:
        argv += ["--transcript", transcript]
    _spawn_detached(argv)
