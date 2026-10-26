from __future__ import annotations

import functools
import json
import logging
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any

import yaml

from src.store_guardrails._frontmatter import match_frontmatter, parse_frontmatter

logger = logging.getLogger(__name__)

WHAT_IT_DOES_MAX = 120
TRY_ASKING_MAX = 200
PITCH_KEYS = ("what_it_does", "try_asking")
_LIMITS = {"what_it_does": WHAT_IT_DOES_MAX, "try_asking": TRY_ASKING_MAX}
_CACHE_MAX = 1024
_CACHE: OrderedDict[str, tuple[tuple, dict]] = OrderedDict()


def _clean(value: Any, key: str) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[: _LIMITS[key]].strip()


def clean_pitch(raw: Any) -> dict[str, str]:
    source = raw if isinstance(raw, dict) else {}
    return {key: _clean(source.get(key), key) for key in PITCH_KEYS}


def pitch_overflow(values: dict[str, str | None]) -> str | None:
    for key in PITCH_KEYS:
        if len(" ".join((values.get(key) or "").split())) > _LIMITS[key]:
            return key
    return None


def pitch_from_text(text: str) -> dict[str, str]:
    return clean_pitch(parse_frontmatter(text))


def set_pitch_in_frontmatter(text: str, values: dict[str, str | None]) -> str:
    changes = {k: " ".join((v or "").split()) for k, v in values.items() if k in PITCH_KEYS and v is not None}
    if not changes:
        return text
    m = match_frontmatter(text)
    if not m:
        return text
    body_start, body_end, match_end = m
    kept: list[str] = []
    skipping = False
    for line in text[body_start:body_end].splitlines():
        key_match = re.match(r"^([A-Za-z_][\w-]*)\s*:", line)
        if key_match:
            skipping = key_match.group(1) in changes
        elif line.strip() and not line[:1].isspace():
            skipping = False
        if not skipping:
            kept.append(line)
    for key, value in changes.items():
        if value:
            kept.append(yaml.safe_dump({key: value}, allow_unicode=True, width=100000).rstrip())
    return f"---\n{chr(10).join(kept)}\n---" + text[match_end:]


def _plugin_json_pitch(plugin_dir: Path) -> dict[str, str]:
    path = plugin_dir / ".claude-plugin" / "plugin.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return clean_pitch(None)
    return clean_pitch(data)


def count_skills(plugin_dir: Path) -> int:
    try:
        return sum(1 for _ in plugin_dir.rglob("SKILL.md"))
    except OSError:
        return 0


def _mtime(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _signature(plugin_dir: Path) -> tuple:
    return (
        _mtime(plugin_dir),
        _mtime(plugin_dir / "skills"),
        _mtime(plugin_dir / ".claude-plugin" / "plugin.json"),
        tuple((str(p), _mtime(p)) for p in sorted(plugin_dir.rglob("SKILL.md"))),
    )


def _remember(key: str, signature: tuple, value: dict) -> dict:
    _CACHE[key] = (signature, value)
    _CACHE.move_to_end(key)
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return value


def _recall(key: str, signature: tuple) -> dict | None:
    hit = _CACHE.get(key)
    if hit is None or hit[0] != signature:
        return None
    _CACHE.move_to_end(key)
    return hit[1]


def _fail_soft(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            logger.warning("skill pitch: could not read %s%r", fn.__name__, args, exc_info=True)
            return {**clean_pitch(None), "skill_count": None}

    return wrapper


@_fail_soft
def store_entity_pitch(entity_id: str, entity_type: str) -> dict[str, Any]:
    from app.utils import get_store_dir

    empty: dict[str, Any] = {**clean_pitch(None), "skill_count": None}
    if entity_type not in ("skill", "plugin"):
        return empty
    plugin_dir = get_store_dir() / entity_id / "plugin"
    signature = _signature(plugin_dir)
    key = f"store:{entity_id}"
    cached = _recall(key, signature)
    if cached is not None:
        return cached
    try:
        if entity_type == "plugin":
            result = {**_plugin_json_pitch(plugin_dir), "skill_count": count_skills(plugin_dir)}
        else:
            skill_md = next(iter(sorted(plugin_dir.rglob("SKILL.md"))), None)
            text = skill_md.read_text(encoding="utf-8", errors="replace") if skill_md else ""
            result = {**pitch_from_text(text), "skill_count": None}
    except OSError:
        logger.warning("skill pitch: unreadable store entity %s", entity_id, exc_info=True)
        return empty
    return _remember(key, signature, result)


@_fail_soft
def curated_plugin_pitch(marketplace_id: str, plugin_name: str, raw: Any) -> dict[str, Any]:
    from app.api.marketplace import _read_metadata_cached
    from app.utils import get_marketplaces_dir
    from src.marketplace_filter import _contained_plugin_dir, _resolve_raw
    from src.marketplace_metadata import get_plugin_section

    section = get_plugin_section(_read_metadata_cached(marketplace_id), plugin_name)
    pitch = clean_pitch(section)
    plugin_dir = _contained_plugin_dir(
        get_marketplaces_dir(), marketplace_id, plugin_name, source=_resolve_raw(raw).get("source")
    )
    skill_count: int | None = None
    if plugin_dir is not None and plugin_dir.is_dir():
        signature = _signature(plugin_dir)
        key = f"curated:{marketplace_id}/{plugin_name}"
        cached = _recall(key, signature)
        if cached is None:
            cached = _remember(
                key, signature, {**_plugin_json_pitch(plugin_dir), "skill_count": count_skills(plugin_dir)}
            )
        skill_count = cached["skill_count"]
        for field in PITCH_KEYS:
            pitch[field] = pitch[field] or cached[field]
    return {**pitch, "skill_count": skill_count}
