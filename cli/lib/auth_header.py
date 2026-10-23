from __future__ import annotations

import sys

import typer

MAX_STDIN_CHARS = 8192

HEADER_HELP = (
    "One request header the receiver needs, as 'Name: value' (Authorization or X-<Name>). "
    "Visible in your shell history and process list: prefer --header-stdin for a real credential."
)
HEADER_STDIN_HELP = "Read the header as 'Name: value' from stdin instead of --header"


def _refuse(message: str) -> typer.Exit:
    typer.echo(f"Error: {message}", err=True)
    return typer.Exit(2)


def _split(line: str) -> dict[str, str]:
    name, separator, value = line.partition(":")
    name, value = name.strip(), value.strip()
    if not separator or not name or not value:
        raise _refuse("the header must look like 'Name: value'")
    return {"name": name, "value": value}


def _from_stdin() -> dict[str, str]:
    raw = sys.stdin.read(MAX_STDIN_CHARS + 1)
    if len(raw) > MAX_STDIN_CHARS:
        raise _refuse(f"the header on stdin is longer than {MAX_STDIN_CHARS} characters")
    if raw.endswith("\r\n"):
        raw = raw[:-2]
    elif raw.endswith("\n"):
        raw = raw[:-1]
    if "\n" in raw or "\r" in raw:
        raise _refuse("stdin must hold exactly one 'Name: value' line")
    return _split(raw)


def header_from_options(header: str | None, header_stdin: bool) -> dict[str, str] | None:
    if header is not None and header_stdin:
        raise _refuse("give --header or --header-stdin, not both")
    if header_stdin:
        return _from_stdin()
    if header is not None:
        return _split(header)
    return None
