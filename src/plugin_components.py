from __future__ import annotations

import logging
from pathlib import Path

from src.store_guardrails._frontmatter import parse_frontmatter

logger = logging.getLogger(__name__)


def read_skill_md(skill_md: Path) -> tuple[str, str | None]:
    """Return ``(name, description)`` for one ``SKILL.md``, frontmatter-first.

    Frontmatter is the source of truth. ``name`` falls back to the SKILL.md's
    parent directory name (the "skill directory") when frontmatter has no
    ``name``; ``description`` falls back to ``None`` (no second line in the
    UI) rather than an empty string.
    """
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    fm = parse_frontmatter(text)
    name = (fm.get("name") or "").strip() or skill_md.parent.name
    description = (fm.get("description") or "").strip() or None
    return name, description


def plugin_skill_entries(
    plugin_dir: Path, *, unreadable: list[Path] | None = None
) -> list[tuple[str, str | None, Path]]:
    """``[(name, description, skill_md)]`` for one plugin root.

    THE definition of "what skills does this plugin have, and what are they
    called", shared by the composer's menu
    (``app.chat.skills_catalog.list_marketplace_skills``), the flattened
    delivery path (``app.chat.marketplace_payload.materialize_plugin_components``)
    and usage attribution of bare skill names
    (``src.marketplace_item_index``). One definition on purpose: when the menu
    and the delivery walked separately, a plugin whose ``SKILL.md`` sits at its
    ROOT was listed by the menu (this walk finds it anywhere) and skipped by the
    delivery (which only looked under ``skills/``) — a menu entry nothing
    answers to. Found by Devin Review on #1552.

    ``name`` is the frontmatter name with the directory name as fallback, which
    is what Claude Code invokes: verified against the CLI with a mismatched pair
    (folder ``folder-name``, frontmatter ``frontmatter-name`` → the command is
    ``/frontmatter-name``).

    A plugin's ``SKILL.md`` may live directly at its root (single-skill plugins,
    e.g. the built-in marketplace) or under ``skills/<name>/SKILL.md``
    (multi-skill plugins, the curated-marketplace and Store convention) — this
    looks anywhere under the plugin root, mirroring
    ``src/store_guardrails/manifest_check.py``'s same defensive scan.
    """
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


def plugin_agent_names(plugin_dir: Path, *, unreadable: list[Path] | None = None) -> list[str]:
    agents_dir = plugin_dir / "agents"
    if not agents_dir.is_dir():
        return []
    names: list[str] = []
    for md in sorted(agents_dir.rglob("*.md")):
        try:
            fm = parse_frontmatter(md.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            logger.warning("plugin components: unreadable agent %s", md, exc_info=True)
            if unreadable is not None:
                unreadable.append(md)
            continue
        names.append((fm.get("name") or "").strip() or md.stem)
    return names
