from __future__ import annotations

import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _label(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _move(source: Path, target: Path) -> str:
    if source == target:
        return "unchanged" if _exists(source) else "absent"
    try:
        if _exists(target):
            aside = target.parent / f"orphaned-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}"
            aside.mkdir(parents=True)
            shutil.move(str(target), str(aside / target.name))
        if not _exists(source):
            return "absent"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
    except OSError as exc:
        logger.exception("could not move %s to %s", source, target)
        return f"error:{type(exc).__name__}"
    return "moved"


def move_email_paths(old_email: str, new_email: str) -> dict[str, str]:
    from app.chat.workdir import _safe_email_dir
    from app.utils import get_data_dir, local_md_filename, uploaded_local_md_dir

    root = get_data_dir()
    users = root / "users"
    local_md = uploaded_local_md_dir()
    pairs = (
        (users / _safe_email_dir(old_email), users / _safe_email_dir(new_email)),
        (local_md / local_md_filename(old_email), local_md / local_md_filename(new_email)),
    )
    return {_label(source, root): _move(source, target) for source, target in pairs}
