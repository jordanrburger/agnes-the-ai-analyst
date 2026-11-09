from __future__ import annotations

import hashlib
import logging
from typing import Any

from app.chat.artifact_harvest import (
    CHAT_ARTIFACT_MAX_FILES,
    OUTPUTS_SUBDIR,
    _entry_type,
    _read_bytes,
    sanitize_filename,
)
from app.chat.provider import SANDBOX_WORKDIR
from app.chat.session_files import OUTPUTS_PREFIX
from src.repositories import chat_turn_outputs_repo
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

OUTPUTS_DIR = f"{SANDBOX_WORKDIR}/{OUTPUTS_SUBDIR}"


def _size_of(entry: Any) -> int:
    size = getattr(entry, "size", None)
    return size if isinstance(size, int) else 0


async def _change_token(files_api: Any, entry: Any) -> str:
    mtime = getattr(entry, "mtime", None)
    if isinstance(mtime, (int, float)):
        return f"{_size_of(entry)}:{mtime}"
    try:
        data = await _read_bytes(files_api, f"{OUTPUTS_DIR}/{entry.name}")
    except Exception:
        return str(_size_of(entry))
    return f"md5:{hashlib.md5(data).hexdigest()}"


def _file_entries(entries: list[Any]) -> list[Any]:
    return [entry for entry in entries if getattr(entry, "name", "") and _entry_type(entry) == "FILE"]


def _newest_tokens(rows: list[dict[str, Any]]) -> dict[str, str]:
    return {str(row["name"]): str(row["change_token"]) for row in rows}


async def record_turn_outputs(session_id: str, turn_id: str, handle: Any) -> list[dict[str, Any]]:
    try:
        repo = chat_turn_outputs_repo()
    except RequiresPostgresBackend:
        return []
    try:
        entries = await handle.files.list(OUTPUTS_DIR)
    except Exception:
        logger.debug("record_turn_outputs: no outputs dir for session %s", session_id)
        return []
    known = _newest_tokens(repo.list_for_session(session_id))
    produced: list[dict[str, Any]] = []
    for entry in _file_entries(entries)[:CHAT_ARTIFACT_MAX_FILES]:
        name = sanitize_filename(entry.name)
        token = await _change_token(handle.files, entry)
        if known.get(name) != token:
            produced.append(
                {
                    "path": f"{OUTPUTS_PREFIX}{name}",
                    "name": name,
                    "size_bytes": _size_of(entry),
                    "change_token": token,
                }
            )
    repo.record(session_id, turn_id, produced)
    return produced
