from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from app.auth.group_sources import entra_config, okta_config
from src.request_memo import active, ensure_request_memo, memoized

OKTA_ADDED_BY = "system:okta-sync"
ENTRA_ADDED_BY = "system:microsoft-sync"
_ENTRA_DESCRIPTION = re.compile(r"^Mirrored from Microsoft Entra group (?P<label>.+) \((?P<id>[^()\s]+)\)$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+$")
_KEY_PREFIXES = ("okta:", "entra:")


def entra_description(label: str, object_id: str) -> str:
    return f"Mirrored from Microsoft Entra group {label} ({object_id})"


def directory_name(group: Mapping[str, Any]) -> str | None:
    name = str(group.get("name") or "")
    description = str(group.get("description") or "").strip()
    created_by = group.get("created_by")
    if name.startswith("okta:") and created_by == OKTA_ADDED_BY:
        return description or None
    if name.startswith("entra:") and created_by == ENTRA_ADDED_BY:
        match = _ENTRA_DESCRIPTION.match(description)
        return match.group("label").strip() or None if match else None
    return None


def _prefix(name: str) -> str:
    if name.startswith("okta:"):
        return memoized(("okta_group_prefix",), lambda: okta_config.load().group_prefix)
    return memoized(("entra_group_prefix",), lambda: entra_config.load().group_prefix)


def _system_names() -> frozenset[str]:
    from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_EVERYONE_GROUP

    return frozenset({SYSTEM_ADMIN_GROUP.casefold(), SYSTEM_EVERYONE_GROUP.casefold()})


def display_name(group: Mapping[str, Any]) -> str | None:
    label = directory_name(group)
    if not label:
        return None
    name = str(group.get("name") or "")
    if name.startswith("entra:") and _EMAIL.match(label):
        label = label.split("@", 1)[0]
    prefix = _prefix(name)
    shown = label[len(prefix) :] if prefix and label.lower().startswith(prefix.lower()) else label
    shown = shown.lstrip("_- \t").strip() or label.strip()
    shown = shown[:1].upper() + shown[1:]
    if shown.casefold() in _system_names():
        return f"{shown} ({'Okta' if name.startswith('okta:') else 'Microsoft'})"
    return shown


def group_label(group: Mapping[str, Any] | str | None) -> str:
    if isinstance(group, Mapping):
        name = str(group.get("name") or "")
        if name.startswith(_KEY_PREFIXES) and "created_by" in group:
            return display_name(group) or name
    else:
        name = str(group or "")
    if not name.startswith(_KEY_PREFIXES):
        return name
    return _label_of(name) or name


def labels_for(names: Iterable[str | None]) -> dict[str, str]:
    with ensure_request_memo():
        return {name: group_label(name) for name in {str(n) for n in names if n}}


def labels_for_keys_in(value: Any) -> dict[str, str]:
    keys: set[str] = set()
    try:
        _collect_keys(value, keys)
    except RecursionError:
        pass
    labels = {key: group_label(key) for key in sorted(keys)}
    return {key: label for key, label in labels.items() if label != key}


def _collect_keys(value: Any, keys: set[str]) -> None:
    if isinstance(value, str):
        if value.startswith(_KEY_PREFIXES):
            keys.add(value)
        elif value[:1] in ("{", "["):
            try:
                _collect_keys(json.loads(value), keys)
            except ValueError:
                return
    elif isinstance(value, Mapping):
        for item in value.values():
            _collect_keys(item, keys)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_keys(item, keys)


def _label_of(name: str) -> str | None:
    from src.repositories import user_groups_repo

    if active():
        return _labels_by_name().get(name)
    row = user_groups_repo().get_by_name(name)
    return display_name(row) if row else None


def _labels_by_name() -> dict[str, str]:
    def build() -> dict[str, str]:
        from src.repositories import user_groups_repo

        labels: dict[str, str] = {}
        for g in user_groups_repo().list_all() or []:
            shown = display_name(g)
            if shown:
                labels[str(g["name"])] = shown
        return labels

    return memoized(("directory_group_labels",), build)
