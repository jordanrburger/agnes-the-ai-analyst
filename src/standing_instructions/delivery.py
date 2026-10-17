from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

from src.standing_instructions import resolver

logger = logging.getLogger(__name__)


def _own_claude_dir(session_dir: Path) -> Path | None:
    claude_dir = session_dir / ".claude"
    if claude_dir.is_symlink():
        claude_dir.unlink()
        shared = session_dir.parent.parent / "workspace" / ".claude"
        if session_dir.parent.name == "sessions" and shared.is_dir() and not shared.is_symlink():
            shutil.copytree(shared, claude_dir, ignore=shutil.ignore_patterns(resolver.RULES_FILENAME))
    return claude_dir if claude_dir.is_dir() else None


def materialize(session: Any, session_dir: Path) -> str | None:
    try:
        snapshot = resolver.for_session(session)
        claude_dir = session_dir / ".claude"
        if snapshot is None or snapshot.text is None:
            if claude_dir.is_dir() and not claude_dir.is_symlink():
                (claude_dir / "rules" / resolver.RULES_FILENAME).unlink(missing_ok=True)
            return None if snapshot is None else snapshot.version
        own = _own_claude_dir(session_dir)
        if own is None:
            own = claude_dir
        (own / "rules").mkdir(parents=True, exist_ok=True)
        (own / "rules" / resolver.RULES_FILENAME).write_text(snapshot.text, encoding="utf-8")
        return snapshot.version
    except Exception:
        logger.exception(
            "standing instructions materialization failed for session %s - spawn continues without them",
            getattr(session, "id", ""),
        )
        return None


def withdraw(session_dir: Path) -> None:
    try:
        claude_dir = Path(session_dir) / ".claude"
        if claude_dir.is_dir() and not claude_dir.is_symlink():
            (claude_dir / "rules" / resolver.RULES_FILENAME).unlink(missing_ok=True)
    except OSError:
        logger.warning("standing instructions file could not be withdrawn from %s", session_dir, exc_info=True)
