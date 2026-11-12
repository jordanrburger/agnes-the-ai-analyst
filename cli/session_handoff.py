from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import httpx
import typer

OUTPUTS_PREFIX = "outputs/"
HELPER_SCRIPT_SUFFIXES = frozenset({".py", ".sh", ".bash", ".js", ".mjs", ".ts", ".rb", ".pl", ".ps1", ".bat"})
LIVE_LISTING_TIMEOUT_S = 40.0
ENGINE_OUTAGE_STATUSES = frozenset({502, 503, 504})


def _is_timeout(exc: BaseException) -> bool:
    return isinstance(exc, httpx.TimeoutException) or isinstance(exc.__cause__, httpx.TimeoutException)


def _is_engine_outage(exc: BaseException) -> bool:
    return getattr(exc, "status_code", None) in ENGINE_OUTAGE_STATUSES


def _fetch_listing(session_id: str, fetch: Callable[..., Any]) -> Any:
    path = f"/api/v1/sessions/{session_id}/files"
    try:
        resp = fetch(path, timeout=LIVE_LISTING_TIMEOUT_S)
    except Exception as exc:
        if not (_is_timeout(exc) or _is_engine_outage(exc)):
            raise
    else:
        if not _is_engine_outage(resp):
            return resp
    return fetch(path, params={"live": "false"})


def session_files(session_id: str, fetch: Callable[..., Any]) -> list[dict]:
    try:
        resp = _fetch_listing(session_id, fetch)
        if resp.status_code != 200:
            return []
        files = resp.json().get("files") or []
    except Exception:  # noqa: BLE001
        return []
    return deliverables(
        [f for f in files if isinstance(f, dict) and str(f.get("path") or "").startswith(OUTPUTS_PREFIX)]
    )


def _is_helper_script(entry: dict) -> bool:
    name = str(entry.get("name") or entry.get("path") or "").lower()
    return os.path.splitext(name)[1] in HELPER_SCRIPT_SUFFIXES


def deliverables(outputs: list[dict]) -> list[dict]:
    kept = [f for f in outputs if not _is_helper_script(f)]
    return kept or outputs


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
