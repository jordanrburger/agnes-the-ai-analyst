from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

from src.standing_instructions import resolver

logger = logging.getLogger(__name__)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    return True


def _own_claude_dir(session_dir: Path) -> Path | None:
    claude_dir = session_dir / ".claude"
    if claude_dir.is_symlink():
        claude_dir.unlink()
        shared = session_dir.parent.parent / "workspace" / ".claude"
        if session_dir.parent.name == "sessions" and shared.is_dir() and not shared.is_symlink():
            shutil.copytree(shared, claude_dir, ignore=shutil.ignore_patterns(resolver.RULES_FILENAME))
    claude_dir.mkdir(exist_ok=True)
    return claude_dir if _inside(claude_dir, session_dir) else None


def remove(session_dir: Path) -> None:
    try:
        (Path(session_dir) / ".claude" / "rules" / resolver.RULES_FILENAME).unlink(missing_ok=True)
    except OSError:
        logger.warning("standing instructions file could not be removed from %s", session_dir, exc_info=True)


def apply(snapshot: resolver.Snapshot | None, session_dir: Path) -> str | None:
    session_dir = Path(session_dir)
    if snapshot is None or snapshot.text is None:
        remove(session_dir)
        return None if snapshot is None else snapshot.version
    own = _own_claude_dir(session_dir)
    if own is None:
        logger.warning("standing instructions refused: .claude of %s is outside the session directory", session_dir)
        remove(session_dir)
        return None
    rules = own / "rules"
    rules.mkdir(exist_ok=True)
    if not _inside(rules, session_dir):
        logger.warning("standing instructions refused: rules of %s is outside the session directory", session_dir)
        return None
    (rules / resolver.RULES_FILENAME).write_text(snapshot.text, encoding="utf-8")
    return snapshot.version


def materialize(session: Any, session_dir: Path) -> str | None:
    try:
        return apply(resolver.for_session(session), session_dir)
    except Exception:
        logger.exception(
            "standing instructions materialization failed for session %s - spawn continues without them",
            getattr(session, "id", ""),
        )
        remove(session_dir)
        return None

