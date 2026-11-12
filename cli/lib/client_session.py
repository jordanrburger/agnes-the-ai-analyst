from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path

CLAUDE_CODE = "claude_code"
CODEX = "codex"
CLIENT_FLAGS = {"claude-code": CLAUDE_CODE, "claude_code": CLAUDE_CODE, "codex": CODEX}

_SESSION_ID = re.compile(r"[A-Za-z0-9_\-]{1,150}")
_ENV = ((CLAUDE_CODE, "CLAUDE_CODE_SESSION_ID"), (CODEX, "CODEX_THREAD_ID"))


def is_session_id(value: str) -> bool:
    return bool(_SESSION_ID.fullmatch(value))


def claude_code_session_id() -> str | None:
    value = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    return value if value and is_session_id(value) else None


def search_session_params() -> dict[str, str]:
    session_id = claude_code_session_id()
    if not session_id:
        return {}
    from cli.lib.private_list import is_private

    workspace = workspace_for_session_lookup()
    if workspace is None or is_private(workspace, session_id):
        return {}
    return {"client_session_id": session_id}


def current_client_session(workspace: Path | None) -> tuple[str, str] | None:
    for client, name in _ENV:
        value = os.environ.get(name, "").strip()
        if value and is_session_id(value):
            return client, value
    if workspace is None:
        return None
    return _newest_transcript(workspace)


def _newest_transcript(workspace: Path) -> tuple[str, str] | None:
    from cli.lib.session_paths import list_session_files

    candidates: list[tuple[float, str, str]] = []
    for path in list_session_files(workspace):
        try:
            candidates.append((path.stat().st_mtime, CLAUDE_CODE, path.stem))
        except OSError:
            continue
    with contextlib.suppress(Exception):
        from cli.clients._codex_sessions import scan
        from cli.clients.codex import CODEX_HOME

        for rollout in scan(workspace, CODEX_HOME())[0]:
            candidates.append((rollout.path.stat().st_mtime, CODEX, rollout.session_id))
    if not candidates:
        return None
    _, client, session_id = max(candidates)
    return (client, session_id) if is_session_id(session_id) else None


def workspace_for_session_lookup() -> Path | None:
    from cli.config import get_workspace_root

    root = get_workspace_root()
    if root:
        return Path(root)
    try:
        from cli.lib.workspace_resolve import resolve_data_workspace

        return resolve_data_workspace()
    except Exception:  # noqa: BLE001
        return None
