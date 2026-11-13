from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from app.auth.group_sources import entra_config, okta_config
from src.request_memo import memoized

OKTA_ADDED_BY = "system:okta-sync"
ENTRA_ADDED_BY = "system:microsoft-sync"
_ENTRA_DESCRIPTION = re.compile(r"^Mirrored from Microsoft Entra group (?P<label>.+) \((?P<id>[^()\s]+)\)$")
_KEY_PREFIXES = ("okta:", "entra:")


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


def display_name(group: Mapping[str, Any]) -> str | None:
    label = directory_name(group)
    if not label:
        return None
    name = str(group.get("name") or "")
    if name.startswith("entra:"):
        label = label.split("@", 1)[0] or label
    prefix = _prefix(name)
    shown = label[len(prefix) :] if prefix and label.lower().startswith(prefix.lower()) else label
    shown = shown.lstrip("_- \t") or label
    return shown[:1].upper() + shown[1:]


def group_label(group: Mapping[str, Any] | str | None) -> str:
    row: Mapping[str, Any] = group if isinstance(group, Mapping) else {"name": group or ""}
    name = str(row.get("name") or "")
    if not name.startswith(_KEY_PREFIXES):
        return name
    return display_name(row) or _labels_by_name().get(name) or name


def labels_for_keys_in(value: Any) -> dict[str, str]:
    keys: set[str] = set()
    _collect_keys(value, keys)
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
