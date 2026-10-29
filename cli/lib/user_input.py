from __future__ import annotations

import codecs
import sys
from pathlib import Path
from typing import NoReturn

import typer

_UTF16_BOMS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)


def bad_byte(exc: UnicodeDecodeError) -> str:
    return f"byte 0x{exc.object[exc.start : exc.start + 1].hex()}"


def not_utf8(name: str, exc: UnicodeDecodeError) -> NoReturn:
    typer.echo(f"Error: {name} is not UTF-8 text ({bad_byte(exc)}); save it as UTF-8 and try again", err=True)
    raise typer.Exit(1) from None


def _encoding_of(path: Path) -> str:
    with path.open("rb") as fh:
        return "utf-16" if fh.read(2) in _UTF16_BOMS else "utf-8-sig"


def decode_user_text(path: str | Path) -> str:
    path = Path(path)
    return path.read_text(encoding=_encoding_of(path))


def read_user_text(path: str | Path) -> str:
    try:
        return decode_user_text(path)
    except UnicodeDecodeError as exc:
        not_utf8(str(path), exc)


def read_user_text_or_stdin(source: str) -> str:
    if source != "-":
        return read_user_text(source)
    try:
        return sys.stdin.read()
    except UnicodeDecodeError as exc:
        not_utf8("stdin", exc)
