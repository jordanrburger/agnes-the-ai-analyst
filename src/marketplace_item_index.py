from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from src.plugin_components import plugin_agent_names, plugin_command_files, plugin_skill_entries

logger = logging.getLogger(__name__)

KIND_SKILL = "skill"
KIND_AGENT = "agent"
KIND_COMMAND = "command"

BareNameIndex = dict[tuple[str, str], tuple[str, str, str, str]]


def _plugin_items(plugin_dir: Path) -> Iterator[tuple[str, str]]:
    for name, _description, _skill_md in plugin_skill_entries(plugin_dir):
        yield KIND_SKILL, name
    for name in plugin_agent_names(plugin_dir):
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

    targets: dict[tuple[str, str], set[tuple[str, str, str, str]]] = {}

    def add(kind: str, name: str, target: tuple[str, str, str, str]) -> None:
        if name:
            targets.setdefault((kind, name), set()).add(target)

    marketplaces_root = get_marketplaces_dir()
    for marketplace_id, plugin_name, raw in curated_plugins:
        plugin_dir = _contained_plugin_dir(
            marketplaces_root, marketplace_id, plugin_name, source=_resolve_raw(raw).get("source")
        )
        if plugin_dir is None or not plugin_dir.is_dir():
            continue
        for kind, item in _plugin_items(plugin_dir):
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
            continue
        for kind, item in _plugin_items(plugin_dir):
            add(kind, item, ("flea", _rollup_type(kind), synthetic_name, item))

    return {key: next(iter(found)) for key, found in targets.items() if len(found) == 1}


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
        flea = store_entities_repo().list_approved_identities()
    except Exception:
        logger.warning("marketplace item index: registry unreadable, bare names stay unattributed", exc_info=True)
        return None
    return load_bare_name_index(curated, flea)


def lookup_bare_name(
    bare_index: BareNameIndex | None,
    skill_name: str | None,
    subagent_type: str | None,
    command_name: str | None,
) -> tuple[str, str, str, str] | None:
    if not bare_index:
        return None
    candidates = (
        (skill_name, (KIND_SKILL,)),
        (subagent_type, (KIND_AGENT,)),
        (command_name, (KIND_COMMAND, KIND_SKILL)),
    )
    for ident, kinds in candidates:
        if not ident or ":" in ident:
            continue
        for kind in kinds:
            hit = bare_index.get((kind, ident))
            if hit is not None:
                return hit
    return None
