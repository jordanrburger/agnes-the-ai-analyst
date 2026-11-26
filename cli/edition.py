from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import NoReturn

import typer

from cli.commands.self_upgrade import APP_BUNDLE_MARKER

APP_EDITION = "app"

OMITTED_PACKAGE_ROOTS = frozenset({"duckdb", "pyarrow", "numpy", "PIL", "anthropic", "openai", "pydantic_ai"})

APP_EDITION_COMMANDS = frozenset(
    {
        "agent",
        "artifact",
        "auth",
        "channel",
        "chat",
        "library",
        "notifications",
        "search",
        "self-update",
        "self-upgrade",
        "status",
        "whoami",
    }
)

APP_EDITION_SUBCOMMANDS = {"profile": frozenset({"list"})}

CODE_COMMAND_UNAVAILABLE = "command_unavailable_in_app"
CODE_BUNDLE_INCOMPLETE = "app_bundle_incomplete"

FULL_CLI_POINTER = "Install the full CLI from the How it works page of your Agnes server (/home#cli)."
HELP_NOTICE = (
    "This is the Agnes app's built-in CLI: it runs the commands the app needs. "
    "Other commands, such as `agnes query`, need the full CLI."
)


def is_app_edition() -> bool:
    try:
        marker = json.loads((Path(sys.prefix) / APP_BUNDLE_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(marker, dict) and marker.get("edition") == APP_EDITION


def is_supported_in_app(path: list[str]) -> bool:
    if not path or path[0] in APP_EDITION_COMMANDS:
        return True
    allowed = APP_EDITION_SUBCOMMANDS.get(path[0])
    return allowed is not None and len(path) > 1 and path[1] in allowed


def resolve_invocation(root, argv: list[str]):
    path: list[str] = []
    command = root
    rest = list(argv)
    for word in argv:
        if word.startswith("-"):
            continue
        child = getattr(command, "commands", {}).get(word)
        if child is None:
            break
        path.append(word)
        command = child
        rest.remove(word)
    return path, command, rest


def wants_json(command, args: list[str]) -> bool:
    try:
        with command.make_context("agnes", list(args), resilient_parsing=True) as context:
            values = dict(context.params)
    except Exception:
        return False
    for param in command.params:
        if param.param_type_name != "option":
            continue
        value = values.get(param.name)
        if "--json" in param.opts and value is True:
            return True
        if {"--format", "-f"} & set(param.opts) and str(value).lower() == "json":
            return True
    return False


def _render(code: str, message: str, path: list[str], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps({"error": code, "message": message, "command": " ".join(path)}, indent=2))
    else:
        typer.echo(message, err=True)


def render_command_unavailable(path: list[str], *, as_json: bool) -> None:
    message = f"`agnes {' '.join(path)}` is not part of the Agnes app's built-in CLI. {FULL_CLI_POINTER}"
    _render(CODE_COMMAND_UNAVAILABLE, message, path, as_json)


def refuse_in_app(path: list[str], *, as_json: bool) -> NoReturn:
    render_command_unavailable(path, as_json=as_json)
    raise typer.Exit(1)


def render_missing_module(exc: ModuleNotFoundError, path: list[str], *, as_json: bool) -> bool:
    if not is_app_edition() or (exc.name or "").split(".")[0] not in OMITTED_PACKAGE_ROOTS:
        return False
    if not is_supported_in_app(path):
        render_command_unavailable(path, as_json=as_json)
        return True
    message = (
        f"`agnes {' '.join(path)}` needs the module {exc.name!r}, which this Agnes app's built-in CLI does not "
        "contain. This is a defect in the app's packaging: update or reinstall the Agnes app."
    )
    _render(CODE_BUNDLE_INCOMPLETE, message, path, as_json)
    return True
