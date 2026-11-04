"""Revision properties: a small flat map an author attaches to one revision.

One validator for every writer (REST, MCP, CLI, ZIP import), run before a
revision is hashed or stored. A map is replaced as a whole: omitted means
inherit from the declared base revision, an object replaces, ``{}`` clears.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from src.artifacts.errors import ArtifactError, InvalidContent


class PropertiesDisabled(ArtifactError):
    def __init__(self) -> None:
        super().__init__("artifact_knowledge_spaces_disabled", 404, "Artifact knowledge spaces are disabled")

MAX_KEYS = 50
MAX_STRING_CHARS = 2000
MAX_LIST_ITEMS = 50
MAX_LIST_ITEM_CHARS = 500
MAX_BYTES = 16 * 1024
KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
RESERVED_KEYS = frozenset({"agnes", "system"})
RESERVED_PREFIXES = ("agnes-", "agnes_")


def _refuse(message: str) -> InvalidContent:
    return InvalidContent(
        f"properties: {message}", hint="send a flat object of text, number, true/false or text-list values"
    )


def _check_text(key: str, text: str) -> None:
    if "\x00" in text:
        raise _refuse(f"{key!r} contains a NUL character")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise _refuse(f"{key!r} is not valid Unicode text") from None


def _check_value(key: str, value: Any) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, str):
        _check_text(key, value)
        if len(value) > MAX_STRING_CHARS:
            raise _refuse(f"{key!r} is over {MAX_STRING_CHARS} characters")
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _refuse(f"{key!r} is not a finite number")
        return
    if isinstance(value, list):
        if len(value) > MAX_LIST_ITEMS:
            raise _refuse(f"{key!r} has more than {MAX_LIST_ITEMS} items")
        for item in value:
            if not isinstance(item, str):
                raise _refuse(f"{key!r} may only list text")
            _check_text(key, item)
            if len(item) > MAX_LIST_ITEM_CHARS:
                raise _refuse(f"an item of {key!r} is over {MAX_LIST_ITEM_CHARS} characters")
        return
    raise _refuse(f"{key!r} must be text, a number, true/false or a list of text (no null, no nesting)")


def validate_properties(value: Any) -> dict[str, Any] | None:
    """The normalized map, or ``None`` when ``value`` is ``None`` (omitted)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _refuse("must be an object")
    if len(value) > MAX_KEYS:
        raise _refuse(f"has more than {MAX_KEYS} keys")
    for key, item in value.items():
        if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
            raise _refuse(f"key {key!r} must match {KEY_PATTERN.pattern}")
        if key in RESERVED_KEYS or key.startswith(RESERVED_PREFIXES):
            raise _refuse(f"key {key!r} is reserved")
        _check_value(key, item)
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    if len(encoded.encode("utf-8")) > MAX_BYTES:
        raise _refuse(f"is over {MAX_BYTES // 1024} KiB")
    return dict(value)


def as_map(value: Any) -> dict[str, Any]:
    """A stored ``properties`` jsonb value as a dict (the driver may hand back text)."""
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value) if isinstance(value, dict) else {}


def refuse_when_off() -> None:
    """Writing a map needs the knowledge-spaces switch; inheriting one never does."""
    from app.artifacts.knowledge import enabled

    if not enabled():
        raise PropertiesDisabled()
