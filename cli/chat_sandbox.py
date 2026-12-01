from __future__ import annotations

import os

import typer

DATA_REASON = (
    "data is served live here, and no token is needed. "
    "Use `agnes catalog` to see the tables and `agnes query` to run SQL."
)
PLUGINS_REASON = (
    "plugins in a chat are installed with the conversation, and a plugin added during a chat "
    "arrives in a new conversation. There is nothing to run."
)
SETUP_REASON = (
    "the chat sets up this workspace, the CLI and your plugins when the conversation starts, "
    "and a plugin added during a chat arrives in a new conversation. There is nothing to run."
)
SIGN_IN_REASON = "the chat signs the CLI in for you, and no token is needed. Do not paste a token here."


def in_chat_sandbox() -> bool:
    return bool(os.environ.get("AGNES_SESSION_ID"))


def stop_in_chat_sandbox(command: str, reason: str = DATA_REASON) -> None:
    if not in_chat_sandbox():
        return
    typer.echo(f"agnes {command} is not used in a chat sandbox: {reason}", err=True)
    raise typer.Exit(0)
