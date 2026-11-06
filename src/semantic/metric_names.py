import re
from collections.abc import Mapping
from typing import Any

_IDENTIFIER_NAME = re.compile(r"^[A-Za-z0-9]+(?:[_\-/][A-Za-z0-9]+)*$")
_IDENTIFIER_SEPARATORS = re.compile(r"[_\-/]+")


def looks_like_identifier(name: str) -> bool:
    return bool(_IDENTIFIER_NAME.fullmatch(name))


def humanize_identifier(name: str) -> str:
    words = [w for w in _IDENTIFIER_SEPARATORS.split(name) if w]
    return " ".join(w.capitalize() for w in words) or name


def readable_name(name: str) -> str:
    return humanize_identifier(name) if looks_like_identifier(name) else name


def metric_reader_name(metric: Mapping[str, Any]) -> str:
    declared = str(metric.get("display_name") or "").strip()
    if declared:
        return declared
    for key in ("name", "id"):
        raw = str(metric.get(key) or "").strip()
        if raw:
            return readable_name(raw)
    return ""
