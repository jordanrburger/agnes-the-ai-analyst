from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer

from cli.lib.user_input import read_user_text


def read_properties_file(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    try:
        data = json.loads(read_user_text(path))
    except (OSError, json.JSONDecodeError) as exc:
        typer.echo(f"Could not read --properties-file {path}: {exc}", err=True)
        raise typer.Exit(2) from exc
    if not isinstance(data, dict):
        typer.echo("--properties-file must hold one JSON object; {} clears the properties.", err=True)
        raise typer.Exit(2)
    return data
