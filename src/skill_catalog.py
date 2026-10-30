from __future__ import annotations

import logging
from pathlib import Path

from src.plugin_components import plugin_skill_entries
from src.session_analysis.skill_proposals import ExistingSkill

logger = logging.getLogger(__name__)

STORE_PAGE = 500


def _marketplace_skills() -> tuple[list[ExistingSkill], bool]:
    from app.utils import get_marketplaces_dir
    from src.marketplace_filter import _contained_plugin_dir, _resolve_raw
    from src.repositories import marketplace_plugins_repo

    root = get_marketplaces_dir()
    out: list[ExistingSkill] = []
    unreadable: list[Path] = []
    for row in marketplace_plugins_repo().list_all():
        if row.get("admin_disabled"):
            continue
        marketplace_id, plugin = row["marketplace_id"], row["name"]
        plugin_dir = _contained_plugin_dir(
            root, marketplace_id, plugin, source=_resolve_raw(row.get("raw")).get("source")
        )
        if plugin_dir is None or not plugin_dir.is_dir():
            continue
        contained = plugin_dir.resolve()
        for name, description, skill_md in plugin_skill_entries(plugin_dir, unreadable=unreadable):
            if not skill_md.resolve().is_relative_to(contained):
                logger.warning("skill catalog: %s leaves its plugin directory; skipped", skill_md)
                continue
            path = skill_md.relative_to(root / marketplace_id).as_posix()
            out.append(
                ExistingSkill(
                    source="marketplace",
                    ref=f"{marketplace_id}/{path}",
                    name=name,
                    description=description or "",
                    location={"marketplace_id": marketplace_id, "plugin": plugin, "path": path},
                )
            )
    if unreadable:
        logger.warning("skill catalog: %d SKILL.md files unreadable", len(unreadable))
    return out, not unreadable


def _store_skills() -> tuple[list[ExistingSkill], bool]:
    from src.repositories import store_entities_repo

    repo = store_entities_repo()
    out: list[ExistingSkill] = []
    skip = 0
    while True:
        rows, total = repo.list(skip=skip, limit=STORE_PAGE, type="skill", visibility_status=["approved"])
        for row in rows:
            out.append(
                ExistingSkill(
                    source="store",
                    ref=str(row["id"]),
                    name=str(row.get("name") or ""),
                    description=str(row.get("description") or row.get("tagline") or ""),
                    location={"entity_id": str(row["id"])},
                )
            )
        skip += len(rows)
        if not rows or skip >= total:
            return out, True


def existing_skills() -> tuple[list[ExistingSkill], bool]:
    out: list[ExistingSkill] = []
    complete = True
    for source in (_marketplace_skills, _store_skills):
        try:
            skills, listed = source()
        except Exception:
            complete = False
            logger.warning("skill catalog: %s failed to list", source.__name__, exc_info=True)
            continue
        out += skills
        complete = complete and listed
    return out, complete
