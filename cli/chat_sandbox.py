from __future__ import annotations

import json
import os

import typer

DATA_REASON = (
    "data is served live here, and no token is needed. "
    "Use `agnes catalog` to see the tables and `agnes query` to run SQL."
)
SETUP_REASON = (
    "the chat sets up this workspace, the CLI and your plugins when the conversation starts, "
    "and a plugin added during a chat arrives in a new conversation. There is nothing to run."
)


def in_chat_sandbox() -> bool:
    return bool(os.environ.get("AGNES_SESSION_ID"))


def stop_in_chat_sandbox(command: str, reason: str = DATA_REASON, *, json_report: dict | None = None) -> None:
    if not in_chat_sandbox():
        return
    message = f"agnes {command} is not used in a chat sandbox: {reason}"
    if json_report is not None:
        typer.echo(json.dumps({**json_report, "skipped": "chat_sandbox", "message": message}))
    else:
        typer.echo(message, err=True)
    raise typer.Exit(0)
