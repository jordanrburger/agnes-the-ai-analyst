from __future__ import annotations

import logging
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
    return f"\n\n{BEGIN}\n\n---\n\n{_views_text()}\n{END}\n"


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


def sync_workspace_views_rails(workspace: Path) -> None:
    claude_md = workspace / "CLAUDE.md"
    try:
        if claude_md.is_symlink() or not claude_md.is_file():
            return
        text = claude_md.read_text(encoding="utf-8")
        synced = sync_views_rails(text)
        if synced != text:
            claude_md.write_text(synced, encoding="utf-8")
            logger.info("workdir: synced the chat views rails with the chat_views switch")
    except (OSError, UnicodeDecodeError):
        logger.warning("workdir: could not sync the chat views rails in %s", claude_md, exc_info=True)
