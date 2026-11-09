from __future__ import annotations

import logging
from typing import Any

from app.chat.artifact_harvest import CHAT_ARTIFACT_MAX_FILES, OUTPUTS_SUBDIR, _entry_type, sanitize_filename
from app.chat.provider import SANDBOX_WORKDIR
from app.chat.session_files import OUTPUTS_PREFIX
from src.repositories import chat_turn_outputs_repo
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)


def _listed_files(entries: list[Any]) -> dict[str, int]:
    files: dict[str, int] = {}
    for entry in entries:
        raw_name = getattr(entry, "name", "") or ""
        if raw_name and _entry_type(entry) == "FILE":
            size = getattr(entry, "size", None)
            files[sanitize_filename(raw_name)] = size if isinstance(size, int) else 0
    return files


def _newest_sizes(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {str(row["name"]): int(row["size_bytes"]) for row in rows}


async def record_turn_outputs(session_id: str, turn_id: str, handle: Any) -> list[dict[str, Any]]:
    try:
        repo = chat_turn_outputs_repo()
    except RequiresPostgresBackend:
        return []
    try:
        entries = await handle.files.list(f"{SANDBOX_WORKDIR}/{OUTPUTS_SUBDIR}")
    except Exception:
        logger.debug("record_turn_outputs: no outputs dir for session %s", session_id)
        return []
    known = _newest_sizes(repo.list_for_session(session_id))
    produced = [
        {"path": f"{OUTPUTS_PREFIX}{name}", "name": name, "size_bytes": size}
        for name, size in _listed_files(entries).items()
        if known.get(name) != size
    ][:CHAT_ARTIFACT_MAX_FILES]
    repo.record(session_id, turn_id, produced)
    return produced
