from __future__ import annotations

from collections.abc import Callable
from typing import Any

import typer


def session_files(session_id: str, fetch: Callable[..., Any]) -> list[dict]:
    try:
        resp = fetch(f"/api/v1/sessions/{session_id}/files", params={"live": "false"})
        if resp.status_code != 200:
            return []
        files = resp.json().get("files") or []
    except Exception:
        return []
    return [f for f in files if isinstance(f, dict) and f.get("path")]


def announce_session(session_id: str | None, fetch: Callable[..., Any]) -> list[dict]:
    if not session_id:
        return []
    typer.echo(f"session: {session_id}", err=True)
    files = session_files(session_id, fetch)
    if not files:
        return []
    typer.echo(f"files ({len(files)}):", err=True)
    for entry in files:
        owner = f"  (session {entry['session_id']})" if entry.get("session_id") else ""
        typer.echo(f"  {entry.get('size_bytes', 0):>10}  {entry['path']}{owner}", err=True)
    typer.echo(f"fetch one with: agnes agent file {session_id} <path>", err=True)
    return files
