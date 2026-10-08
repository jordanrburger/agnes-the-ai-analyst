from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.plugin_components import plugin_agent_names, plugin_command_files, plugin_skill_entries

logger = logging.getLogger(__name__)

KIND_SKILL = "skill"
KIND_AGENT = "agent"
KIND_COMMAND = "command"

Target = tuple[str, str, str, str]


@dataclass(frozen=True)
class BareNameIndex:
    targets: dict[tuple[str, str], frozenset[Target]] = field(default_factory=dict)
    complete: bool = True

    def candidates(self, kind: str, name: str) -> frozenset[Target]:
        return self.targets.get((kind, name), frozenset())

    def get(self, kind: str, name: str) -> Target | None:
        found = self.candidates(kind, name)
        return next(iter(found)) if len(found) == 1 else None


def _plugin_items(plugin_dir: Path, unreadable: list[Path]) -> Iterator[tuple[str, str]]:
    for name, _description, _skill_md in plugin_skill_entries(plugin_dir, unreadable=unreadable):
        yield KIND_SKILL, name
    for name in plugin_agent_names(plugin_dir, unreadable=unreadable):
        yield KIND_AGENT, name
    for md in plugin_command_files(plugin_dir):
        yield KIND_COMMAND, md.stem


def _rollup_type(kind: str) -> str:
    return KIND_AGENT if kind == KIND_AGENT else KIND_SKILL


def build_bare_name_index(
    curated_plugins: Iterable[tuple[str, str, Any]],
    flea_entities: Iterable[tuple[str, str, str]],
) -> BareNameIndex:
    from app.utils import get_marketplaces_dir, get_store_dir
    from src.marketplace_filter import _contained_plugin_dir, _resolve_raw

    targets: dict[tuple[str, str], set[Target]] = {}
    unreadable: list[Path] = []
    missing: list[Path] = []

    def add(kind: str, name: str, target: Target) -> None:
        if name:
            targets.setdefault((kind, name), set()).add(target)

    marketplaces_root = get_marketplaces_dir()
    for marketplace_id, plugin_name, raw in curated_plugins:
        plugin_dir = _contained_plugin_dir(
            marketplaces_root, marketplace_id, plugin_name, source=_resolve_raw(raw).get("source")
        )
        if plugin_dir is None:
            continue
        if not plugin_dir.is_dir():
            missing.append(plugin_dir)
            continue
        for kind, item in _plugin_items(plugin_dir, unreadable):
            add(kind, item, ("curated", _rollup_type(kind), plugin_name, item))

    store_root = get_store_dir()
    for entity_id, synthetic_name, entity_type in flea_entities:
        if entity_type in (KIND_SKILL, KIND_AGENT):
            add(entity_type, synthetic_name, ("flea", entity_type, "", synthetic_name))
            continue
        if entity_type != "plugin":
            continue
        plugin_dir = store_root / entity_id / "plugin"
        if not plugin_dir.is_dir():
            missing.append(plugin_dir)
            continue
        for kind, item in _plugin_items(plugin_dir, unreadable):
            add(kind, item, ("flea", _rollup_type(kind), synthetic_name, item))

    if missing or unreadable:
        logger.warning(
            "marketplace item index: %d plugin directories missing, %d files unreadable; index is partial",
            len(missing),
            len(unreadable),
        )
    return BareNameIndex(
        targets={key: frozenset(found) for key, found in targets.items()},
        complete=not missing and not unreadable,
    )


def load_bare_name_index(
    curated_plugins: Iterable[tuple[str, str, Any]],
    flea_entities: Iterable[tuple[str, str, str]],
) -> BareNameIndex | None:
    try:
        return build_bare_name_index(curated_plugins, flea_entities)
    except Exception:
        logger.warning(
            "marketplace item index: plugin directories unreadable, bare names stay unattributed", exc_info=True
        )
        return None


def load_bare_name_index_from_repos() -> BareNameIndex | None:
    from src.repositories import marketplace_plugins_repo, store_entities_repo

    try:
        curated = [(r["marketplace_id"], r["name"], r.get("raw")) for r in marketplace_plugins_repo().list_all()]
        flea = store_entities_repo().list_deliverable_identities()
    except Exception:
        logger.warning("marketplace item index: registry unreadable, bare names stay unattributed", exc_info=True)
        return None
    return load_bare_name_index(curated, flea)


def _bare(ident: str | None) -> str | None:
    if not ident or ":" in ident:
        return None
    return ident


def lookup_bare_name(
    bare_index: BareNameIndex | None,
    skill_name: str | None,
    subagent_type: str | None,
    command_name: str | None,
) -> Target | None:
    if bare_index is None or not bare_index.complete or not bare_index.targets:
        return None
    skill = _bare(skill_name)
    if skill is not None:
        hit = bare_index.get(KIND_SKILL, skill)
        if hit is not None:
            return hit
    agent = _bare(subagent_type)
    if agent is not None:
        hit = bare_index.get(KIND_AGENT, agent)
        if hit is not None:
            return hit
    command = _bare(command_name)
    if command is not None:
        found = bare_index.candidates(KIND_COMMAND, command) | bare_index.candidates(KIND_SKILL, command)
        if len(found) == 1:
            return next(iter(found))
    return None
