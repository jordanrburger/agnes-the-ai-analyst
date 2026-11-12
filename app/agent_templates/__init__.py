from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from src.store_guardrails._frontmatter import match_frontmatter, parse_frontmatter

BUILTIN_PREFIX = "builtin:"
_DIR = Path(__file__).parent
_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")

TEXT_KEYS = (
    "title",
    "description",
    "role",
    "tone",
    "greeting",
    "category",
    "suggested_schedule",
    "suggested_schedule_text",
    "suggested_schedule_prompt",
    "suggested_data",
)


def split_names(value: str) -> list[str]:
    seen: list[str] = []
    for part in (value or "").split(","):
        name = part.strip()
        if name and name.casefold() not in {s.casefold() for s in seen}:
            seen.append(name)
    return seen


def template_fields(text: str) -> dict[str, Any]:
    fm = parse_frontmatter(text) or {}
    span = match_frontmatter(text)
    body = text[span[2] :].strip() if span else text.strip()
    out: dict[str, Any] = {"instructions": body}
    for key in TEXT_KEYS:
        out[key] = str(fm.get(key) or "").strip()
    out["suggested_data"] = split_names(out["suggested_data"])
    return out


PRESET_SOURCE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")
PRESET_CONNECTION_MODES = ("owner", "owner_only", "each_person")


def _preset_sources(raw: Any) -> list[str]:
    items = raw if isinstance(raw, list) else str(raw or "").split(",")
    out: list[str] = []
    for item in items:
        slug = str(item or "").strip().lower()
        if slug and PRESET_SOURCE_RE.match(slug) and slug not in out:
            out.append(slug)
    return out


def _preset_schedules(raw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        schedule_local = " ".join(str(item.get("schedule_local") or item.get("schedule") or "").split())
        prompt = str(item.get("prompt") or "").strip()
        if name and schedule_local and prompt:
            out.append(
                {
                    "name": name,
                    "schedule_local": schedule_local,
                    "prompt": prompt,
                    "enabled": item.get("enabled") is not False,
                }
            )
    return out


def template_presets(text: str) -> dict[str, Any]:
    span = match_frontmatter(text)
    raw: Any = None
    if span:
        try:
            raw = yaml.safe_load(text[span[0] : span[1]])
        except yaml.YAMLError:
            raw = None
    block = raw.get("presets") if isinstance(raw, dict) else None
    if not isinstance(block, dict):
        return {}
    mode = str(block.get("connection_mode") or "").strip().lower()
    return {
        "sources": _preset_sources(block.get("sources")),
        "connection_mode": mode if mode in PRESET_CONNECTION_MODES else "",
        "schedules": _preset_schedules(block.get("schedules")),
    }


def _load(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    return {"slug": path.stem, **template_fields(text), "presets": template_presets(text)}


def load_builtin(slug: str) -> dict[str, Any] | None:
    if not _SLUG_RE.match(slug):
        return None
    path = _DIR / f"{slug}.md"
    return _load(path) if path.is_file() else None


def list_builtins() -> list[dict[str, Any]]:
    return [_load(p) for p in sorted(_DIR.glob("*.md"))]
