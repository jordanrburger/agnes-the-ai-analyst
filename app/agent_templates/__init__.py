from __future__ import annotations

import re
from pathlib import Path
from typing import Any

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


def _load(path: Path) -> dict[str, Any]:
    return {"slug": path.stem, **template_fields(path.read_text(encoding="utf-8"))}


def load_builtin(slug: str) -> dict[str, Any] | None:
    if not _SLUG_RE.match(slug):
        return None
    path = _DIR / f"{slug}.md"
    return _load(path) if path.is_file() else None


def list_builtins() -> list[dict[str, Any]]:
    return [_load(p) for p in sorted(_DIR.glob("*.md"))]
