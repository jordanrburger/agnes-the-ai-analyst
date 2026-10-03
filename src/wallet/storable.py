from __future__ import annotations

from typing import Any

_DROP = object()


def storable_text(value: str) -> str | None:
    text = value.replace("\x00", "")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return text


def _storable(value: Any) -> Any:
    if isinstance(value, str):
        text = storable_text(value)
        return _DROP if text is None else text
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            name = storable_text(str(key))
            cleaned = _storable(item)
            if name is not None and cleaned is not _DROP:
                out[name] = cleaned
        return out
    if isinstance(value, list | tuple):
        return [cleaned for cleaned in (_storable(item) for item in value) if cleaned is not _DROP]
    if value is None or isinstance(value, bool | int | float):
        return value
    return _storable(str(value))


def storable_json(value: Any) -> Any:
    cleaned = _storable(value)
    return None if cleaned is _DROP else cleaned
