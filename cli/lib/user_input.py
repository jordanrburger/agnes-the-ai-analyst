from __future__ import annotations

import codecs
import io
import sys
from pathlib import Path
from typing import NoReturn

import typer

_UTF16_BOMS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)


def bad_byte(exc: UnicodeDecodeError) -> str:
    return f"byte 0x{exc.object[exc.start : exc.start + 1].hex()}"


def bad_argument_byte(exc: UnicodeEncodeError) -> str | None:
    failed = exc.object[exc.start : exc.end]
    if (
        exc.encoding == "utf-8"
        and failed
        and all("\udc80" <= char <= "\udcff" for char in failed)
        and any(failed in argument for argument in sys.argv[1:])
    ):
        return f"byte 0x{ord(failed[0]) - 0xDC00:02x}"
    return None


def not_utf8(name: str, exc: UnicodeDecodeError) -> NoReturn:
    typer.echo(f"Error: {name} is not UTF-8 text ({bad_byte(exc)}); save it as UTF-8 and try again", err=True)
    raise typer.Exit(1) from None


def unreadable(name: str | Path, exc: OSError) -> NoReturn:
    if isinstance(exc, FileNotFoundError):
        typer.echo(f"Path not found: {name}", err=True)
    else:
        typer.echo(f"Error: cannot read {name}: {exc.strerror or exc}", err=True)
    raise typer.Exit(1) from None


def decode_user_text(path: str | Path) -> str:
    raw = Path(path).read_bytes()
    encoding = "utf-16" if raw[:2] in _UTF16_BOMS else "utf-8-sig"
    return io.TextIOWrapper(io.BytesIO(raw), encoding=encoding).read()


def read_user_text(path: str | Path) -> str:
    try:
        return decode_user_text(path)
    except UnicodeDecodeError as exc:
        not_utf8(str(path), exc)


def read_user_file(path: str | Path) -> str:
    try:
        return read_user_text(path)
    except OSError as exc:
        unreadable(path, exc)


def read_user_text_or_stdin(source: str) -> str:
    if source != "-":
        return read_user_text(source)
    try:
        return sys.stdin.read()
    except UnicodeDecodeError as exc:
        not_utf8("stdin", exc)
