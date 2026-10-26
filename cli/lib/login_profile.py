from __future__ import annotations

import typer

from cli.config import _same_server, load_config, resolve_server_url
from cli.lib.tty import stdin_is_interactive
from cli.profile import ProfileSuggestion, active_profile, suggest_profile_for


def _conflict_message(name: str, current: str, target: str, keep_name: str) -> str:
    return (
        f"Profile '{name}' already signs in to {current}. Nothing was changed.\n"
        f"  To keep it and add {target} as another CLI profile, run:\n"
        f"    agnes --profile {keep_name} auth login --server {target}\n"
        f"  To point profile '{name}' at {target} instead, re-run with --replace."
    )


def _ask(name: str, current: str, target: str, suggestion: ProfileSuggestion) -> str | None:
    kind = "existing" if suggestion.exists else "new"
    typer.echo(f"Profile '{name}' already signs in to {current}.")
    typer.echo(f"  1) Keep it, sign in to {target} as {kind} profile '{suggestion.name}'")
    typer.echo(f"  2) Replace: point profile '{name}' at {target}")
    typer.echo("  3) Cancel")
    choice = typer.prompt("Choose", default="1", show_choices=False)
    while choice not in ("1", "2", "3"):
        typer.echo(f"Error: {choice!r} is not one of '1', '2', '3'.")
        choice = typer.prompt("Choose", default="1", show_choices=False)
    if choice == "3":
        typer.echo("Cancelled. Nothing was changed.")
        raise typer.Exit(1)
    return suggestion.name if choice == "1" else None


def choose_login_profile(explicit_server: str | None, replace: bool) -> str | None:
    if not explicit_server or replace:
        return None
    target = resolve_server_url(explicit_server)
    current = (load_config() or {}).get("server")
    if not target or not current or _same_server(str(current), target):
        return None
    current = str(current).rstrip("/")
    name = active_profile()
    suggestion = suggest_profile_for(target)
    if suggestion is None or not stdin_is_interactive():
        keep_name = suggestion.name if suggestion else "<name>"
        typer.echo(_conflict_message(name, current, target, keep_name), err=True)
        raise typer.Exit(2)
    return _ask(name, current, target, suggestion)


def print_profile_usage(name: str | None) -> None:
    if name:
        typer.echo(f"Use this instance with: agnes --profile {name} <command>")
        typer.echo(f"  (or export AGNES_PROFILE={name})")
