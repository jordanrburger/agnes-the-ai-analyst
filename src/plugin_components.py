from __future__ import annotations

import logging
from pathlib import Path

from src.frontmatter import match_frontmatter, parse_frontmatter

logger = logging.getLogger(__name__)


def read_skill_md(skill_md: Path) -> tuple[str, str | None]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    fm = parse_frontmatter(text)
    name = (fm.get("name") or "").strip() or skill_md.parent.name
    description = (fm.get("description") or "").strip() or None
    return name, description


def skill_has_frontmatter(skill_md: Path) -> bool:
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return match_frontmatter(text) is not None


def plugin_skill_entries(
    plugin_dir: Path, *, unreadable: list[Path] | None = None
) -> list[tuple[str, str | None, Path]]:
    out: list[tuple[str, str | None, Path]] = []
    for skill_md in sorted(plugin_dir.rglob("SKILL.md")):
        try:
            name, description = read_skill_md(skill_md)
        except OSError:
            logger.warning("plugin components: unreadable SKILL.md %s", skill_md, exc_info=True)
            if unreadable is not None:
                unreadable.append(skill_md)
            continue
        out.append((name, description, skill_md))
    return out


def plugin_command_files(plugin_dir: Path) -> list[Path]:
    commands_dir = plugin_dir / "commands"
    if not commands_dir.is_dir():
        return []
    return sorted(commands_dir.rglob("*.md"))


def plugin_agent_entries(plugin_dir: Path, *, unreadable: list[Path] | None = None) -> list[tuple[str, Path]]:
    agents_dir = plugin_dir / "agents"
    if not agents_dir.is_dir():
        return []
    entries: list[tuple[str, Path]] = []
    for md in sorted(agents_dir.rglob("*.md")):
        try:
            fm = parse_frontmatter(md.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            logger.warning("plugin components: unreadable agent %s", md, exc_info=True)
            if unreadable is not None:
                unreadable.append(md)
            continue
        entries.append(((fm.get("name") or "").strip() or md.stem, md))
    return entries


def plugin_agent_names(plugin_dir: Path, *, unreadable: list[Path] | None = None) -> list[str]:
    return [name for name, _md in plugin_agent_entries(plugin_dir, unreadable=unreadable)]
