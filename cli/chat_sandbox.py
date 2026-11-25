from __future__ import annotations

import os

import typer


def stop_in_chat_sandbox(command: str) -> None:
    if not os.environ.get("AGNES_SESSION_ID"):
        return
    typer.echo(
        f"agnes {command} is not used in a chat sandbox: data is served live here, and no token is needed. "
        "Use `agnes catalog` to see the tables and `agnes query` to run SQL.",
        err=True,
    )
    raise typer.Exit(0)
