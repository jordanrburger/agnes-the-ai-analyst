from __future__ import annotations

import logging
import os
import stat
import tempfile
from functools import cache
from pathlib import Path

logger = logging.getLogger(__name__)

_RAILS_FILE = Path(__file__).with_name("views_rails.md")
BEGIN = "<!-- agnes:chat-views -->"
END = "<!-- /agnes:chat-views -->"


@cache
def _views_text() -> str:
    return _RAILS_FILE.read_text(encoding="utf-8")


def _enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("chat_views"))


def views_rails() -> str:
    if not _enabled():
        return ""
    from app.instance_config import with_brand

    return f"\n\n{BEGIN}\n\n---\n\n{with_brand(_views_text())}\n{END}\n"


def without_views_rails(text: str) -> str:
    start = text.find(BEGIN)
    if start == -1:
        return text
    end = text.find(END, start)
    if end == -1:
        return text
    return (text[:start].rstrip() + "\n" + text[end + len(END) :].lstrip("\n")).rstrip() + "\n"


def sync_views_rails(text: str) -> str:
    if BEGIN not in text and not _enabled():
        return text
    base = without_views_rails(text)
    rails = views_rails()
    return base.rstrip() + rails if rails else base


_synced: dict[Path, tuple[int, bool]] = {}


def _write_atomically(path: Path, text: str) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".CLAUDE.md.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def sync_workspace_views_rails(workspace: Path) -> None:
    claude_md = workspace / "CLAUDE.md"
    enabled = _enabled()
    try:
        if claude_md.is_symlink() or not claude_md.is_file():
            return
        stamp = claude_md.stat().st_mtime_ns
        if _synced.get(claude_md) == (stamp, enabled):
            return
        text = claude_md.read_text(encoding="utf-8")
        synced = sync_views_rails(text)
        if synced != text:
            _write_atomically(claude_md, synced)
            logger.info("workdir: synced the chat views rails with the chat_views switch")
            stamp = claude_md.stat().st_mtime_ns
        _synced[claude_md] = (stamp, enabled)
    except (OSError, UnicodeDecodeError):
        logger.warning("workdir: could not sync the chat views rails in %s", claude_md, exc_info=True)
