from __future__ import annotations

import sys
from pathlib import Path
from typing import NoReturn

import typer

USER_INPUT_ENCODING = "utf-8-sig"


def not_utf8(name: str, exc: UnicodeDecodeError) -> NoReturn:
    typer.echo(
        f"Error: {name} is not UTF-8 text (byte {exc.object[exc.start]:#04x}); save it as UTF-8 and try again",
        err=True,
    )
    raise typer.Exit(1) from None


def read_user_text(path: str | Path) -> str:
    try:
        return Path(path).read_text(encoding=USER_INPUT_ENCODING)
    except UnicodeDecodeError as exc:
        not_utf8(str(path), exc)


def read_user_text_or_stdin(source: str) -> str:
    if source != "-":
        return read_user_text(source)
    try:
        return sys.stdin.read()
    except UnicodeDecodeError as exc:
        not_utf8("stdin", exc)
