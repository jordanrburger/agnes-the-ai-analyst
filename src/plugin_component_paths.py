from __future__ import annotations

from pathlib import Path
from typing import Any

from src import marketplace_filter

FILE_COMPONENT_SUFFIX = {"agents": ".md", "hooks": ".json"}


def declared_entries(key: str, value: Any) -> list[Any] | None:
    if value is None or (key == "hooks" and isinstance(value, dict)):
        return None
    return value if isinstance(value, list) else [value]


def installable_entries(key: str, entries: list[Any], plugin_dir: Path, base: Path) -> list[Any]:
    served: list[Any] = []
    for entry in entries:
        for item in _entry_files(key, entry, plugin_dir, base):
            if item not in served:
                served.append(item)
    return served


def _entry_files(key: str, entry: Any, plugin_dir: Path, base: Path) -> list[Any]:
    if not isinstance(entry, str):
        return [entry] if key == "hooks" and isinstance(entry, dict) else []
    target = plugin_dir / entry
    try:
        if not target.resolve().is_relative_to(base):
            return []
    except (OSError, RuntimeError):
        return []
    if key == "hooks" and target.is_dir():
        target = target / "hooks.json"
        if target.resolve() == base / "hooks" / "hooks.json":
            return []
    if target.is_file():
        files = [target]
    elif key == "agents" and target.is_dir():
        files = sorted(target.rglob("*.md"))
    else:
        return []
    return [
        f"./{rel}"
        for f in files
        if f.suffix == FILE_COMPONENT_SUFFIX[key] and (rel := _served_rel(f, base)) is not None
    ]


def _served_rel(path: Path, base: Path) -> str | None:
    if marketplace_filter.escapes_base(path, [base]):
        return None
    rel_parts = path.resolve().relative_to(base).parts
    if marketplace_filter.is_unserved_path(rel_parts):
        return None
    return "/".join(rel_parts)
