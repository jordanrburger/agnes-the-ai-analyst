from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


class AmbiguousGroup(ValueError):
    def __init__(self, ref: str, matches: list[Mapping[str, Any]]) -> None:
        self.ref = ref
        self.matches = matches
        super().__init__(f"{ref!r} matches more than one group; use an id instead: {describe(matches)}")


def describe(groups: Iterable[Mapping[str, Any]]) -> str:
    return ", ".join(sorted(_described(g) for g in groups))


def match_group(ref: str, groups: Iterable[Mapping[str, Any]]) -> str | None:
    text = ref.strip()
    if not text:
        return None
    rows = list(groups)
    if any(str(g["id"]) == text for g in rows):
        return text
    for same in (lambda value: value == text, lambda value: value.casefold() == text.casefold()):
        found = {str(g["id"]): g for g in rows if same(_key(g)) or same(_name(g))}
        if len(found) == 1:
            return next(iter(found))
        if found:
            raise AmbiguousGroup(text, list(found.values()))
    return None


def _name(group: Mapping[str, Any]) -> str:
    return str(group.get("name") or "")


def _key(group: Mapping[str, Any]) -> str:
    return str(group.get("key") or _name(group))


def _described(group: Mapping[str, Any]) -> str:
    name, key = _name(group), _key(group)
    return f"{name} [{key}] (id {group['id']})" if key != name else f"{name} (id {group['id']})"
